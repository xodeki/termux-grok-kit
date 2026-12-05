"""Wait for a one-time code to arrive by e-mail, then print / copy / type it.

All processing of the code happens locally; the code is never sent to any API.
"""
from __future__ import annotations

import subprocess
import threading
import time

from . import mail

STOP = threading.Event()


def _watch(acct: mail.Account, timeout: float, poll: float, result: dict, lock: threading.Lock) -> None:
    deadline = time.time() + timeout
    m, nxt = None, 0
    while not STOP.is_set() and time.time() < deadline:
        try:
            if m is None:
                m = mail.connect(acct)
                nxt = mail.uidnext(m)
            new = mail.uidnext(m)
            if new > nxt:
                for uid in range(new - 1, nxt - 1, -1):  # newest first
                    msg = mail.fetch_message(m, uid)
                    if msg is None:
                        continue
                    code = mail.extract_code(mail.subject_of(msg), mail.body_text(msg))
                    if code:
                        with lock:
                            if not STOP.is_set():
                                result.update(code=code, account=acct.user, subject=mail.subject_of(msg))
                                STOP.set()
                        return
                nxt = new
            time.sleep(poll)
        except Exception:
            try:
                if m:
                    m.logout()
            except Exception:
                pass
            m = None
            time.sleep(1.0)
    try:
        if m:
            m.logout()
    except Exception:
        pass


def wait_for_code(accounts: list[mail.Account], timeout: float = 300.0, poll: float = 1.0) -> dict | None:
    """Watch all accounts in parallel; return {'code','account','subject'} or None on timeout."""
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


def copy_to_clipboard(code: str) -> None:
    subprocess.run(["termux-clipboard-set", code], check=False)


def vibrate(ms: int = 200) -> None:
    try:
        subprocess.Popen(["termux-vibrate", "-d", str(ms)])
    except OSError:
        pass
