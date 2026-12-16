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
    noticed_at: float | None = None,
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
    if noticed_at is not None and noticed_at <= received_at:
        # Split our own share: noticing the change vs. fetching and reading the message.
        lines.append(
            f"stages: noticed {format_local_time(noticed_at)}, "
            f"fetch+read {received_at - noticed_at:.2f}s"
        )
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
    noticed_at: float | None = None,
    stop: threading.Event | None = None,
) -> tuple[bool, bool]:
    """Fetch UIDs (newest first). Return (found_code, fetched_any_message).

    noticed_at: when the watcher saw the mailbox change (before fetching).
    fetched_any_message is False when none of the new UIDs could be read yet.
    """
    fetched_any = False
    for uid in range(new - 1, nxt - 1, -1):
        msg = mail.fetch_message(m, uid)
        if msg is None:
            continue
        fetched_any = True
        code = mail.extract_code(mail.subject_of(msg), mail.body_text(msg))
        if not code:
            continue
        stop = STOP if stop is None else stop
        with lock:
            if not stop.is_set():
                result.update(
                    code=code,
                    account=acct.user,
                    subject=mail.subject_of(msg),
                    from_header=mail.from_header_of(msg),
                    date=msg.get("Date") or "",
                    internaldate=getattr(msg, "_internaldate_ts", None),
                    received_at=time.time(),
                    detected_via=detected_via,
                    noticed_at=noticed_at,
                )
                stop.set()
        return True, True
    return False, fetched_any


PENDING_RETRY_WINDOW = 10.0  # IDLE watcher re-checks this long when a pushed change is not readable yet
NET_WARN_AFTER = 3  # consecutive connection failures before the one-time warning


class WatchHealth:
    """Tracks per-account connection trouble so otp never fails silently.

    * Login rejected (MailAuthError): permanent. The account is reported once
      (bilingual, with the masked address but never the password) and its watchers stop.
      Other accounts keep being watched. When every account is rejected, STOP is
      set so the wait ends at once instead of running to the timeout.
    * Other errors (network, DNS, TLS, dropped connection): retried as before, but
      after NET_WARN_AFTER failures in a row a warning is printed once per account.
    """

    def __init__(self, accounts: list, quiet: bool = False, stream=None,
                 stop: threading.Event | None = None):
        import sys
        self.stream = stream if stream is not None else sys.stderr
        self.quiet = quiet
        self.total = len(accounts)
        self.lock = threading.Lock()
        self.auth_failed: dict[str, str] = {}
        self.net_streak: dict[str, int] = {}
        self.net_warned: set[str] = set()
        # Stop signal of the current wait_for_code run (set per run, see wait_for_code).
        self.stop = STOP if stop is None else stop

    def _say(self, text: str) -> None:
        if not self.quiet:
            print(text, file=self.stream, flush=True)

    def failed(self, acct, exc: BaseException) -> bool:
        """Record a failure. Return True if this account must stop being watched."""
        key = acct.user.strip().lower()
        if isinstance(exc, mail.MailAuthError) or mail.is_auth_error(exc):
            with self.lock:
                if key in self.auth_failed:
                    return True
                self.auth_failed[key] = type(exc).__name__
                raw = exc.args[0] if exc.args else ""
                if isinstance(raw, (bytes, bytearray)):
                    raw = bytes(raw).decode("utf-8", "replace")
                reason = " ".join(str(raw).split()).strip("b'")[:160]
                pw = getattr(acct, "password", "") or ""
                if pw and pw in reason:
                    reason = reason.replace(pw, "****")
                self._say(
                    f"error: IMAP login rejected for {mail.mask_email(acct.user)}"
                    + (f" ({reason})" if reason else "")
                    + "\n"
                    "  Check the app password (wrong or revoked?) and that IMAP is enabled for this account.\n"
                    f"エラー: {mail.mask_email(acct.user)} の IMAP ログインが拒否されました"
                    + (f"（{reason}）" if reason else "")
                    + "\n"
                    "  アプリパスワード（誤り・失効）と、このアカウントで IMAP が有効かを確認してください。"
                )
                if len(self.auth_failed) >= self.total:
                    self.stop.set()
            return True
        with self.lock:
            n = self.net_streak.get(key, 0) + 1
            self.net_streak[key] = n
            if n >= NET_WARN_AFTER and key not in self.net_warned:
                self.net_warned.add(key)
                kind = type(exc).__name__
                self._say(
                    f"warning: cannot connect to the mail server for {mail.mask_email(acct.user)} "
                    f"({kind}); still retrying\n"
                    f"警告: {mail.mask_email(acct.user)} のメールサーバーに接続できません（{kind}）。再試行を続けます"
                )
        return False

    def ok(self, acct) -> None:
        key = acct.user.strip().lower()
        with self.lock:
            self.net_streak[key] = 0

    @property
    def all_auth_failed(self) -> bool:
        return self.total > 0 and len(self.auth_failed) >= self.total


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
    health: "WatchHealth | None" = None,
    stop: threading.Event | None = None,
) -> None:
    stop = STOP if stop is None else stop
    deadline = time.time() + timeout
    m = None
    nxt = 0
    use_idle = mode == "idle"
    via = "idle" if mode == "idle" else "poll"
    noticed_at = None
    probed = False
    pending = False  # a change was seen but its new UID could not be fetched yet
    pending_new = 0
    pending_since = 0.0
    try:
        while not stop.is_set() and time.time() < deadline:
            try:
                if m is None:
                    m = opener(acct, mailbox)
                    nxt = mail.uidnext(m, mailbox)
                    if health is not None:
                        health.ok(acct)
                    if use_idle:
                        use_idle = mail.supports_idle(m)
                        if not use_idle:
                            if not fallback_to_poll:
                                return
                            via = "poll"
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                if pending and not use_idle:
                    # The poll saw a change but the new message was not readable yet.
                    found, fetched = _scan_new_uids(
                        m, nxt, nxt + 1, acct, result, lock,
                        detected_via=via, noticed_at=noticed_at,
                        stop=stop)
                    if found:
                        return
                    if fetched:
                        pending = False
                        nxt = nxt + 1
                        if pending_new > nxt:
                            pending = True  # more announced UIDs remain
                        else:
                            pending_new = 0
                    elif time.time() - pending_since > PENDING_RETRY_WINDOW:
                        pending = False  # give up re-reading; do not stall on a UID gap
                        nxt = max(nxt, pending_new)
                        pending_new = 0
                    elif stop.wait(poll):
                        break
                    continue
                elif pending:
                    # IDLE reported a change whose message was not readable yet.
                    # Re-check for a short while before going back into IDLE.
                    pending = False
                    retry_end = min(pending_since + PENDING_RETRY_WINDOW, deadline)
                    while not stop.is_set() and time.time() < retry_end:
                        if stop.wait(poll):
                            break
                        new = mail.uidnext(m, mailbox)
                        if new <= nxt:
                            new = nxt + 1
                        found, fetched = _scan_new_uids(
                            m, nxt, max(new, nxt + 1), acct, result, lock,
                            detected_via=via, noticed_at=noticed_at,
                        stop=stop)
                        if found:
                            return
                        if fetched:
                            nxt = max(new, nxt + 1)
                            break
                    else:
                        if not stop.is_set():
                            nxt = max(nxt, pending_new)  # window over: do not stall on a gap
                    pending_new = 0
                    continue
                if use_idle:
                    try:
                        changed = mail.idle_wait(
                            m,
                            timeout=min(remaining, mail.IDLE_SLICE),
                            should_stop=stop.is_set,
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
                    noticed_at = time.time()
                    new = mail.uidnext(m, mailbox)
                    if new <= nxt and via == "idle":
                        # The server pushed EXISTS, so something changed even if
                        # STATUS UIDNEXT is still a stale value: probe the next UID.
                        new = nxt + 1
                        probed = True
                    else:
                        probed = False
                else:
                    end_cycle = time.time() + min(60.0, remaining)
                    saw = False
                    new = nxt
                    while not stop.is_set() and time.time() < end_cycle:
                        new = mail.poll_uidnext(
                            m, mailbox, method=poll_method, since_uid=nxt,
                        )
                        if new > nxt:
                            noticed_at = time.time()
                            saw = True
                            break
                        if stop.wait(poll):  # interruptible sleep
                            break
                    if not saw:
                        if stop.is_set() or time.time() >= deadline:
                            break
                        continue
                if stop.is_set():
                    break
                if new <= nxt:
                    continue
                found, fetched = _scan_new_uids(m, nxt, new, acct, result, lock, detected_via=via,
                                                noticed_at=noticed_at, stop=stop)
                if found:
                    return
                probed = False
                if not fetched:
                    # The change was announced but no new message could be read yet:
                    # do not skip past it (bounded by PENDING_RETRY_WINDOW).
                    if not pending:
                        pending_since = time.time()
                    pending = True
                    pending_new = max(pending_new, new)
                    continue
                pending = False
                nxt = new
            except Exception as e:
                try:
                    if m:
                        m.logout()
                except Exception:
                    pass
                m = None
                if health is not None and health.failed(acct, e):
                    return  # login rejected: permanent, this watcher stops
                stop.wait(1.0)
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
    health: "WatchHealth | None" = None,
) -> dict | None:
    """Watch all accounts in parallel; return a result dict or None on timeout.

    mode: "hybrid" (IDLE + a second connection polling every 0.5s; first to
    see a new UID wins), "idle", or "poll".
    poll_method: "noop" (default, NOOP+STATUS on a selected INBOX, like the
    earlier Termux helper), "examine", or "status".
    opener(acct, mailbox) may be injected in tests; default is mail.connect.
    """
    # One stop signal per run: watchers of an earlier run may still be closing
    # their connections in the background and must not stop or be stopped by this run.
    stop = threading.Event()
    STOP.clear()
    result: dict = {}
    if health is not None:
        health.stop = stop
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
                args=(a, timeout, poll, result, lock, "idle", mailbox, _open, False, poll_method, health, stop),
                daemon=True,
            ))
            threads.append(threading.Thread(
                target=_watch,
                args=(a, timeout, poll, result, lock, "poll", mailbox, _open, False, poll_method, health, stop),
                daemon=True,
            ))
        else:
            threads.append(threading.Thread(
                target=_watch,
                args=(a, timeout, poll, result, lock, mode, mailbox, _open, mode == "idle", poll_method, health, stop),
                daemon=True,
            ))
    for t in threads:
        t.start()
    # Return as soon as a code is stored (or every watcher has stopped).
    # Joining every thread here made printing wait for the slowest watcher's
    # IDLE DONE + LOGOUT round trips. The watchers are daemon threads and close
    # their connections in the background.
    end = time.time() + timeout + 5
    while not result and time.time() < end:
        if stop.wait(0.05):
            break  # code stored, or every login rejected
        if not any(t.is_alive() for t in threads):
            break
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
