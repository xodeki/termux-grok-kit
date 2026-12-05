"""Wait for a one-time code to arrive by e-mail, then print / copy / type it.

All processing of the code happens locally; the code is never sent to any API.
"""
from __future__ import annotations

import subprocess
import threading
import time
from datetime import datetime
from email.utils import parsedate_to_datetime

from . import mail

STOP = threading.Event()


def format_local_time(ts: float) -> str:
    """Device-local clock as HH:MM:SS.mmm."""
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def format_hms(ts: float) -> str:
    """Device-local clock as HH:MM:SS (1-second precision, for Date/INTERNALDATE)."""
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def mail_age_seconds(date_header: str, received_ts: float) -> float | None:
    """Seconds from the message Date header to received_ts, or None if unparseable."""
    if not (date_header or "").strip():
        return None
    try:
        dt = parsedate_to_datetime(date_header)
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return received_ts - dt.timestamp()


def _mail_date_ts(date_header: str) -> float | None:
    if not (date_header or "").strip():
        return None
    try:
        dt = parsedate_to_datetime(date_header)
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.timestamp()


def format_timing_report(
    *,
    started_at: float,
    received_at: float,
    finished_at: float,
    copy_s: float | None = None,
    type_s: float | None = None,
    printed_s: float | None = None,
    mail_date: str | None = None,
    internaldate: float | None = None,
    detected_via: str | None = None,
) -> list[str]:
    """Human-readable timing lines (no account addresses)."""
    lines = [
        f"received {format_local_time(received_at)} "
        f"(waited {received_at - started_at:.2f}s)",
    ]
    composed = _mail_date_ts(mail_date or "")
    arrived = internaldate
    parts: list[str] = []
    if composed is not None:
        parts.append(f"mail {format_hms(composed)}")
    if arrived is not None:
        bit = f"gmail {format_hms(arrived)}"
        if composed is not None:
            bit += f" ({arrived - composed:+.0f}s delivery)"
        parts.append(bit)
    if parts:
        detect_from = arrived if arrived is not None else composed
        via = f" via {detected_via}" if detected_via in ("poll", "idle") else ""
        parts.append(
            f"received {format_local_time(received_at)} "
            f"({received_at - detect_from:+.1f}s detect{via})"
        )
        lines.append(" → ".join(parts))
    if printed_s is not None:
        lines.append(f"printed in {printed_s:.2f}s")
    if copy_s is not None:
        lines.append(f"copied in {copy_s:.2f}s")
    if type_s is not None:
        lines.append(f"typed in {type_s:.2f}s")
    lines.append(f"total {finished_at - started_at:.2f}s")
    return lines


def _scan_new_uids(
    m, nxt: int, new: int, acct, result: dict, lock: threading.Lock,
    detected_via: str | None = None,
) -> bool:
    """Fetch UIDs (newest first). Return True if a code was stored and STOP set."""
    for uid in range(new - 1, nxt - 1, -1):
        msg = mail.fetch_message(m, uid)
        if msg is None:
            continue
        code = mail.extract_code(mail.subject_of(msg), mail.body_text(msg))
        if not code:
            continue
        with lock:
            if not STOP.is_set():
                result.update(
                    code=code,
                    account=acct.user,
                    subject=mail.subject_of(msg),
                    from_header=mail.from_header_of(msg),
                    date=msg.get("Date") or "",
                    internaldate=getattr(msg, "_internaldate_ts", None),
                    received_at=time.time(),
                    detected_via=detected_via,
                )
                STOP.set()
        return True
    return False


def _watch(
    acct: mail.Account,
    timeout: float,
    poll: float,
    result: dict,
    lock: threading.Lock,
    mode: str,
    mailbox: str,
    opener,
    fallback_to_poll: bool,
    poll_method: str = "noop",
) -> None:
    deadline = time.time() + timeout
    m = None
    nxt = 0
    use_idle = mode == "idle"
    via = "idle" if mode == "idle" else "poll"
    try:
        while not STOP.is_set() and time.time() < deadline:
            try:
                if m is None:
                    m = opener(acct, mailbox)
                    nxt = mail.uidnext(m, mailbox)
                    if use_idle:
                        use_idle = mail.supports_idle(m)
                        if not use_idle:
                            if not fallback_to_poll:
                                return
                            via = "poll"
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                if use_idle:
                    try:
                        changed = mail.idle_wait(
                            m,
                            timeout=min(remaining, mail.IDLE_SLICE),
                            should_stop=STOP.is_set,
                        )
                    except mail.IdleUnsupported:
                        if not fallback_to_poll:
                            return
                        use_idle = False
                        via = "poll"
                        continue
                    # Pure IDLE: only inspect UIDNEXT after an EXISTS-style push.
                    if not changed:
                        continue
                    new = mail.uidnext(m, mailbox)
                else:
                    end_cycle = time.time() + min(60.0, remaining)
                    saw = False
                    new = nxt
                    while not STOP.is_set() and time.time() < end_cycle:
                        new = mail.poll_uidnext(
                            m, mailbox, method=poll_method, since_uid=nxt,
                        )
                        if new > nxt:
                            saw = True
                            break
                        time.sleep(poll)
                    if not saw:
                        if STOP.is_set() or time.time() >= deadline:
                            break
                        continue
                if STOP.is_set():
                    break
                if new <= nxt:
                    continue
                if _scan_new_uids(m, nxt, new, acct, result, lock, detected_via=via):
                    return
                nxt = new
            except Exception:
                try:
                    if m:
                        m.logout()
                except Exception:
                    pass
                m = None
                time.sleep(1.0)
    finally:
        try:
            if m:
                m.logout()
        except Exception:
            pass


def wait_for_code(
    accounts: list[mail.Account],
    timeout: float = 300.0,
    poll: float = 0.5,
    mode: str = "hybrid",
    mailbox: str = "INBOX",
    opener=None,
    poll_method: str = "noop",
) -> dict | None:
    """Watch all accounts in parallel; return a result dict or None on timeout.

    mode: "hybrid" (IDLE + a second connection polling every 0.5s; first to
    see a new UID wins), "idle", or "poll".
    poll_method: "noop" (default, NOOP+STATUS on a selected INBOX, like the
    earlier Termux helper), "search", "examine", or "status".
    opener(acct, mailbox) may be injected in tests; default is mail.connect.
    """
    STOP.clear()
    result: dict = {}
    lock = threading.Lock()
    mode = (mode or "hybrid").lower()
    if mode not in ("hybrid", "idle", "poll"):
        mode = "hybrid"
    mailbox = (mailbox or "INBOX").strip() or "INBOX"
    poll_method = (poll_method or "noop").lower()
    if poll_method not in mail.POLL_METHODS:
        poll_method = "noop"

    def _open(acct, box):
        if opener is not None:
            return opener(acct, box)
        return mail.connect(acct, mailbox=box)

    threads: list[threading.Thread] = []
    for a in accounts:
        if mode == "hybrid":
            threads.append(threading.Thread(
                target=_watch,
                args=(a, timeout, poll, result, lock, "idle", mailbox, _open, False, poll_method),
                daemon=True,
            ))
            threads.append(threading.Thread(
                target=_watch,
                args=(a, timeout, poll, result, lock, "poll", mailbox, _open, False, poll_method),
                daemon=True,
            ))
        else:
            threads.append(threading.Thread(
                target=_watch,
                args=(a, timeout, poll, result, lock, mode, mailbox, _open, mode == "idle", poll_method),
                daemon=True,
            ))
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 5)
    return result or None


def warmup_termux_api(timeout: float = 20.0) -> None:
    """Pre-spawn Termux:API without touching the clipboard.

    `termux-clipboard-get` / `termux-clipboard-set` at startup are avoided:
    a write shows Android's copy toast, and on Android 13+ a read can show a
    'pasted from' toast. `termux-battery-status` is a harmless probe that only
    starts the API process. It does not remove the 1–3 s typical cost of a
    later `termux-clipboard-set`.
    """
    try:
        subprocess.run(
            ["termux-battery-status"],
            capture_output=True, timeout=timeout, check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass


def warmup_clipboard(timeout: float = 20.0) -> None:
    """Deprecated alias; does not read or write the clipboard."""
    warmup_termux_api(timeout)


def copy_to_clipboard(code: str, timeout: float = 20.0) -> None:
    subprocess.run(
        ["termux-clipboard-set", code],
        check=False, timeout=timeout, capture_output=True,
    )


def vibrate(ms: int = 200) -> None:
    try:
        subprocess.Popen(["termux-vibrate", "-d", str(ms)])
    except OSError:
        pass
