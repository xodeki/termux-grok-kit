"""IMAP helpers: read-only access to your own mailbox (Gmail app password, Yahoo Japan, ...).

Credentials come from environment variables or a 0600 accounts file; nothing is stored in the repo.

  GMAIL_ADDRESS / GMAIL_APP_PASSWORD     one account via env
  IMAP_HOST                              default imap.gmail.com
  --accounts-file FILE                   several accounts, one per line:  user@example.com:app-password
                                         (optional 3rd field: user:pass:imap.host)
"""
from __future__ import annotations

import email
import imaplib
import os
import re
import stat
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.message import Message

DEFAULT_HOST = "imap.gmail.com"

# Words that usually precede a one-time code (English + Japanese).
_KEY = (r"(?:認証コード|確認コード|検証コード|セキュリティコード|ワンタイムパスワード|パスコード|"
        r"認証番号|確認番号|ワンタイム|passcode|verification\s*code|security\s*code|OTP|PIN|コード|code)")
RE_STRICT = re.compile(_KEY + r"(?:\s+is\b)?[\s：:=【】\[\]「」]*(\d{4,8})(?!\d)", re.I)
RE_SUBJECT_6 = re.compile(r"(?<!\d)(\d{6})(?!\d)")


@dataclass
class Account:
    user: str
    password: str
    host: str = DEFAULT_HOST


def accounts_from_env() -> list[Account]:
    user, pw = os.environ.get("GMAIL_ADDRESS", ""), os.environ.get("GMAIL_APP_PASSWORD", "")
    if user and pw:
        return [Account(user, pw.replace(" ", ""), os.environ.get("IMAP_HOST", DEFAULT_HOST))]
    return []


def accounts_from_file(path: str) -> list[Account]:
    path = os.path.expanduser(path)
    mode = os.stat(path).st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"{path} is readable by others; run: chmod 600 {path}")
    out: list[Account] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(":")
            if len(parts) < 2:
                continue
            host = parts[2] if len(parts) > 2 else DEFAULT_HOST
            out.append(Account(parts[0].strip(), parts[1].strip().replace(" ", ""), host.strip()))
    return out


def load_accounts(accounts_file: str | None) -> list[Account]:
    accts = accounts_from_file(accounts_file) if accounts_file else accounts_from_env()
    if not accts:
        raise SystemExit("No mail account configured. Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD "
                         "(see .env.example) or pass --accounts-file.")
    return accts


def connect(acct: Account) -> imaplib.IMAP4_SSL:
    m = imaplib.IMAP4_SSL(acct.host)
    m.login(acct.user, acct.password)
    m.select("INBOX", readonly=True)
    return m


def uidnext(m: imaplib.IMAP4_SSL) -> int:
    m.noop()
    _, d = m.status("INBOX", "(UIDNEXT)")
    return int(re.search(rb"UIDNEXT (\d+)", d[0]).group(1))


def subject_of(msg: Message) -> str:
    return str(make_header(decode_header(msg.get("Subject", ""))))


def body_text(msg: Message) -> str:
    plain, html = "", ""
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ct = part.get_content_type()
        if ct not in ("text/plain", "text/html"):
            continue
        raw = part.get_payload(decode=True) or b""
        text = raw.decode(part.get_content_charset() or "utf-8", errors="ignore")
        if ct == "text/plain":
            plain += text
        else:
            html += re.sub(r"<[^>]+>", " ", text)
    return plain or html


def extract_code(subject: str, body: str) -> str | None:
    """Return a 4-8 digit one-time code found in the subject/body, or None."""
    for text in (subject, body):
        m = RE_STRICT.search(text)
        if m:
            return m.group(1)
    m = RE_SUBJECT_6.search(subject)
    return m.group(1) if m else None


def fetch_message(m: imaplib.IMAP4_SSL, uid: int) -> Message | None:
    _, data = m.uid("FETCH", str(uid), "(BODY.PEEK[])")  # PEEK: does not mark as read
    if not data or not isinstance(data[0], tuple):
        return None
    return email.message_from_bytes(data[0][1])


def recent_messages(acct: Account, limit: int = 10) -> list[tuple[str, str, str]]:
    """Return up to `limit` newest (from, subject, body) tuples, newest first."""
    m = connect(acct)
    try:
        nxt = uidnext(m)
        out = []
        for uid in range(nxt - 1, max(0, nxt - 1 - limit * 3), -1):  # scan a few extra for gaps
            msg = fetch_message(m, uid)
            if msg is None:
                continue
            out.append((str(make_header(decode_header(msg.get("From", "")))),
                        subject_of(msg), body_text(msg)))
            if len(out) >= limit:
                break
        return out
    finally:
        try:
            m.logout()
        except Exception:
            pass
