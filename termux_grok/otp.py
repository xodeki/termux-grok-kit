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


def format_timing_report(
    *,
    started_at: float,
    received_at: float,
    finished_at: float,
    copy_s: float | None = None,
    type_s: float | None = None,
    printed_s: float | None = None,
    mail_date: str | None = None,
) -> list[str]:
    """Human-readable timing lines (no account addresses)."""
    lines = [
        f"received {format_local_time(received_at)} "
        f"(waited {received_at - started_at:.2f}s)",
    ]
    delay = mail_age_seconds(mail_date or "", received_at)
    if delay is not None:
        lines.append(
            f"mail {format_local_time(received_at - delay)} → received in {delay:.2f}s"
        )
    if printed_s is not None:
        lines.append(f"printed in {printed_s:.2f}s")
    if copy_s is not None:
        lines.append(f"copied in {copy_s:.2f}s")
    if type_s is not None:
        lines.append(f"typed in {type_s:.2f}s")
    lines.append(f"total {finished_at - started_at:.2f}s")
    return lines


def _watch(acct: mail.Account, timeout: float, poll: float, result: dict, lock: threading.Lock) -> None:
    deadline = time.time() + timeout
    m = None
    nxt = 0
    use_idle = None
    try:
        while not STOP.is_set() and time.time() < deadline:
            try:
                if m is None:
                    m = mail.connect(acct)
                    nxt = mail.uidnext(m)
                    if use_idle is None:
                        use_idle = mail.supports_idle(m)
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                if use_idle:
                    try:
                        mail.idle_wait(
                            m,
                            timeout=min(remaining, mail.IDLE_SLICE),
                            should_stop=STOP.is_set,
                        )
                    except mail.IdleUnsupported:
                        use_idle = False
                        continue
                else:
                    # Short-interval NOOP + UIDNEXT poll (old otp_idle.py used 0.5s).
                    end_cycle = time.time() + min(60.0, remaining)
                    saw = False
                    while not STOP.is_set() and time.time() < end_cycle:
                        new = mail.uidnext(m)
                        if new > nxt:
                            saw = True
                            break
                        time.sleep(poll)
                    if not saw and (STOP.is_set() or time.time() >= deadline):
                        break
                if STOP.is_set():
                    break
                new = mail.uidnext(m)
                if new <= nxt:
                    continue
                for uid in range(new - 1, nxt - 1, -1):  # newest first; never rescan older UIDs
                    msg = mail.fetch_message(m, uid)
                    if msg is None:
                        continue
                    code = mail.extract_code(mail.subject_of(msg), mail.body_text(msg))
                    if code:
                        with lock:
                            if not STOP.is_set():
                                result.update(
                                    code=code,
                                    account=acct.user,
                                    subject=mail.subject_of(msg),
                                    from_header=mail.from_header_of(msg),
                                    date=msg.get("Date") or "",
                                    received_at=time.time(),
                                )
                                STOP.set()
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


def wait_for_code(accounts: list[mail.Account], timeout: float = 300.0, poll: float = 0.5) -> dict | None:
    """Watch all accounts in parallel; return a result dict or None on timeout.

    On success the dict has: code, account, subject, date, received_at.
    """
    STOP.clear()
    result: dict = {}
    lock = threading.Lock()
    threads = [threading.Thread(target=_watch, args=(a, timeout, poll, result, lock), daemon=True)
               for a in accounts]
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
