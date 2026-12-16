"""IMAP helpers: read-only access to your own mailbox (Gmail app password, Yahoo Japan, ...).

Credentials come from environment variables and/or a 0600 accounts file; nothing is stored in the repo.

  GMAIL_ADDRESS / GMAIL_APP_PASSWORD     main account via env (always merged if set)
  IMAP_HOST                              default imap.gmail.com
  TERMUX_GROK_ACCOUNTS                   optional path to an accounts file
  ~/.config/termux-grok/accounts         auto-used when present and no path was given
  --accounts-file FILE                   explicit file (still merged with env)
                                         one per line: user@example.com:app-password[:imap.host]
"""
from __future__ import annotations

import email
import email.policy
import imaplib
import os
import re
import select
import socket
import stat
import time
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parseaddr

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


DEFAULT_ACCOUNTS_FILE = "~/.config/termux-grok/accounts"


def accounts_from_file(path: str) -> list[Account]:
    path = os.path.expanduser(path)
    mode = os.stat(path).st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(
            f"accounts file {path} is readable by others "
            f"(mode {stat.S_IMODE(mode):04o}). Run: chmod 600 {path}"
        )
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


def resolve_accounts_file(accounts_file: str | None) -> tuple[str | None, bool]:
    """Return (path, required).

    required is True when the user pointed at a path explicitly (--accounts-file
    or $TERMUX_GROK_ACCOUNTS), so a missing file is an error. The default
    ~/.config/termux-grok/accounts is used only if that file exists.
    """
    if accounts_file:
        return os.path.expanduser(accounts_file), True
    env_path = os.environ.get("TERMUX_GROK_ACCOUNTS", "").strip()
    if env_path:
        return os.path.expanduser(env_path), True
    default = os.path.expanduser(DEFAULT_ACCOUNTS_FILE)
    if os.path.isfile(default):
        return default, False
    return None, False


def merge_accounts(env_accts: list[Account], file_accts: list[Account]) -> list[Account]:
    """Env accounts first, then file accounts. Dedupe by lowercase address; file wins."""
    order: list[Account] = []
    index: dict[str, int] = {}
    for acct in env_accts + file_accts:
        key = acct.user.strip().lower()
        if not key:
            continue
        if key in index:
            order[index[key]] = acct
        else:
            index[key] = len(order)
            order.append(acct)
    return order


def load_accounts(accounts_file: str | None) -> list[Account]:
    """Load the env account (if set) plus accounts from a file, merged and deduped.

    A plain `otp` run (no --accounts-file) uses $TERMUX_GROK_ACCOUNTS or
    ~/.config/termux-grok/accounts when that file exists. Env is always merged
    when GMAIL_ADDRESS / GMAIL_APP_PASSWORD are set. The env account stays
    first so triage (which reads accounts[0]) keeps the same default mailbox.
    """
    env_accts = accounts_from_env()
    path, required = resolve_accounts_file(accounts_file)
    file_accts: list[Account] = []
    if path:
        if not os.path.isfile(path):
            if required:
                raise SystemExit(f"accounts file not found: {path}")
        else:
            file_accts = accounts_from_file(path)
    accts = merge_accounts(env_accts, file_accts)
    if not accts:
        raise SystemExit(
            "No mail account configured. Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD "
            "(see .env.example) and/or create ~/.config/termux-grok/accounts "
            "(chmod 600), one address:app-password[:imap.host] per line."
        )
    return accts


def quote_mailbox(name: str) -> str:
    """Quote an IMAP mailbox name if needed. INBOX stays unquoted."""
    name = (name or "INBOX").strip() or "INBOX"
    if name.upper() == "INBOX":
        return "INBOX"
    if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
        return name
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


class MailAuthError(Exception):
    """The server rejected the login (wrong / revoked app password, IMAP off).

    Permanent: retrying cannot succeed. The message never contains the password.
    """


def is_auth_error(exc: BaseException) -> bool:
    """True when an exception means the server rejected the credentials.

    imaplib raises IMAP4.error when LOGIN is answered with NO/BAD. IMAP4.abort
    (a dropped connection) is a subclass of IMAP4.error but is transient.
    """
    return isinstance(exc, imaplib.IMAP4.error) and not isinstance(exc, imaplib.IMAP4.abort)


def connect(acct: Account, mailbox: str = "INBOX") -> imaplib.IMAP4:
    m = imaplib.IMAP4_SSL(acct.host)
    try:
        m.login(acct.user, acct.password)
    except imaplib.IMAP4.error as e:
        try:
            m.shutdown()
        except Exception:
            pass
        if is_auth_error(e):
            raise MailAuthError(str(e)) from None
        raise
    box = (mailbox or "INBOX").strip() or "INBOX"
    typ, _ = m.select(quote_mailbox(box), readonly=True)
    if typ != "OK":
        raise RuntimeError(f"could not select mailbox {box!r}")
    setattr(m, "_mailbox", box)
    remember_exists(m)
    return m


def uidnext(m: imaplib.IMAP4, mailbox: str | None = None) -> int:
    """Return UIDNEXT via STATUS alone (may be cached on some Gmail sessions)."""
    box = mailbox or getattr(m, "_mailbox", None) or "INBOX"
    typ, d = m.status(quote_mailbox(box), "(UIDNEXT)")
    if typ != "OK" or not d or d[0] is None:
        raise RuntimeError("UIDNEXT status failed")
    blob = d[0] if isinstance(d[0], (bytes, bytearray)) else str(d[0]).encode()
    match = re.search(rb"UIDNEXT (\d+)", blob)
    if not match:
        raise RuntimeError(f"UIDNEXT not found in {blob!r}")
    return int(match.group(1))


def exists_count(m: imaplib.IMAP4) -> int | None:
    """Latest untagged `* n EXISTS` seen on this connection, or None."""
    items = m.untagged_responses.get("EXISTS") or []
    for raw in reversed(items):
        blob = raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode()
        match = re.search(rb"(\d+)", blob)
        if match:
            return int(match.group(1))
    return None


def remember_exists(m: imaplib.IMAP4) -> None:
    """Store the EXISTS count from the last SELECT/EXAMINE/NOOP on this connection."""
    n = exists_count(m)
    if n is not None:
        setattr(m, "_exists", n)


def uidnext_from_responses(m: imaplib.IMAP4) -> int | None:
    """Read UIDNEXT from untagged responses (after SELECT/EXAMINE)."""
    items = list(m.untagged_responses.get("UIDNEXT") or [])
    if items:
        raw = items[-1]
        blob = raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode()
        match = re.search(rb"(\d+)", blob)
        if match:
            return int(match.group(1))
    for item in m.untagged_responses.get("OK") or []:
        blob = item if isinstance(item, (bytes, bytearray)) else str(item).encode()
        match = re.search(rb"UIDNEXT (\d+)", blob)
        if match:
            return int(match.group(1))
    return None


def parse_search_uids(data) -> list[int]:
    uids: list[int] = []
    for item in data or []:
        if not item:
            continue
        blob = item if isinstance(item, (bytes, bytearray)) else str(item).encode()
        for part in blob.split():
            if part.isdigit():
                uids.append(int(part))
    return uids


def exists_grew(m: imaplib.IMAP4) -> bool:
    """True if the EXISTS count on this connection is higher than the remembered one."""
    prev = getattr(m, "_exists", None)
    now = exists_count(m)
    return prev is not None and now is not None and now > prev


POLL_METHODS = ("noop", "examine", "status")


def poll_uidnext(
    m: imaplib.IMAP4,
    mailbox: str | None = None,
    method: str = "noop",
    since_uid: int | None = None,
) -> int:
    """Look for a new UIDNEXT using one poll method on a selected mailbox.

    - noop (default): NOOP then STATUS UIDNEXT — a classic polling loop
      on a persistent selected INBOX.
    - examine: re-EXAMINE the mailbox and read the fresh UIDNEXT.
    - status: STATUS UIDNEXT only (Gmail may serve a cached value).
    """
    method = (method or "noop").lower()
    if method not in POLL_METHODS:
        method = "noop"
    box = mailbox or getattr(m, "_mailbox", None) or "INBOX"
    if method == "status":
        return uidnext(m, box)
    if method == "noop":
        typ, _ = m.noop()
        if typ != "OK":
            raise RuntimeError("NOOP failed")
        # NOOP makes the server report pending mailbox changes (`* n EXISTS`).
        # Use that count as well, in case the STATUS reply is a stale cached value.
        grew = exists_grew(m)
        remember_exists(m)
        nxt = uidnext(m, box)
        if grew and since_uid and nxt <= since_uid:
            return since_uid + 1
        return nxt
    if method == "examine":
        typ, _ = m.select(quote_mailbox(box), readonly=True)
        if typ != "OK":
            raise RuntimeError(f"EXAMINE {box!r} failed")
        setattr(m, "_mailbox", box)
        remember_exists(m)
        got = uidnext_from_responses(m)
        if got is not None:
            return got
        return uidnext(m, box)
    raise ValueError(f"unknown poll method {method}")


def _decode_header_value(value: str) -> str:
    """Unfold and decode an RFC 2047 header (encoded-words, folded lines)."""
    value = re.sub(r"\r?\n[ \t]+", " ", value).strip()
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _subject_from_header_bytes(header: bytes) -> str:
    """Pull Subject out of raw RFC 5322 header bytes (handles folded lines)."""
    m = re.search(rb"(?im)^Subject:\s*((?:[^\r\n]|\r?\n[ \t])*)", header)
    if not m:
        return ""
    chunk = m.group(1)
    for enc in ("utf-8", "latin-1"):
        try:
            return _decode_header_value(chunk.decode(enc))
        except UnicodeDecodeError:
            continue
    return _decode_header_value(chunk.decode("utf-8", "replace"))


def subject_of(msg: Message) -> str:
    value = msg.get("Subject")
    if value is not None and str(value).strip():
        return _decode_header_value(str(value))
    raw = getattr(msg, "_raw_headers", None)
    if raw:
        return _subject_from_header_bytes(raw)
    return ""


def from_header_of(msg: Message) -> str:
    value = msg.get("From")
    if value is not None and str(value).strip():
        return _decode_header_value(str(value))
    raw = getattr(msg, "_raw_headers", None)
    if not raw:
        return ""
    m = re.search(rb"(?im)^From:\s*((?:[^\r\n]|\r?\n[ \t])*)", raw)
    if not m:
        return ""
    return _decode_header_value(m.group(1).decode("utf-8", "replace"))


def mask_email(addr: str) -> str:
    """Mask a local-part, e.g. alice@example.com -> a***@example.com."""
    addr = (addr or "").strip()
    if "@" not in addr:
        return "***" if addr else ""
    local, domain = addr.split("@", 1)
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"


def format_sender(from_header: str, own_addresses: list[str] | None = None) -> str:
    """Display name and domain for --show-source; never an unmasked address."""
    name, addr = parseaddr(from_header or "")
    name = _decode_header_value(name).strip().strip('"')
    addr = addr.strip()
    domain = addr.split("@", 1)[1] if "@" in addr else ""
    own = {a.strip().lower() for a in (own_addresses or []) if a}
    if name and domain:
        return f"{name} ({domain})"
    if name:
        return name
    if domain and addr.lower() in own:
        return domain
    if addr:
        return mask_email(addr)
    return "unknown"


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
    got = plain or html
    if got:
        return got
    return getattr(msg, "_text_preview", "") or ""


def extract_code(subject: str, body: str) -> str | None:
    """Return a 4-8 digit one-time code found in the subject/body, or None."""
    for text in (subject, body):
        m = RE_STRICT.search(text)
        if m:
            return m.group(1)
    m = RE_SUBJECT_6.search(subject)
    return m.group(1) if m else None


# Peek headers + the first 16 KiB of text only (no attachments). PEEK does not mark as read.
FETCH_SPEC = "(INTERNALDATE BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.16384>)"
FETCH_TEXT_LIMIT = 16384
IDLE_SLICE = 28 * 60  # re-IDLE before the common 29–30 min server cutoff


class IdleUnsupported(RuntimeError):
    """Server rejected IDLE; caller should fall back to NOOP polling."""


def fetch_literals(data) -> list[bytes]:
    """Collect literal payloads from an imaplib FETCH response list."""
    parts: list[bytes] = []
    if not data:
        return parts
    for item in data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            parts.append(bytes(item[1]))
    return parts


_HEADER_DESC = re.compile(rb"BODY(?:\.PEEK)?\[HEADER|RFC822\.HEADER", re.I)
_TEXT_DESC = re.compile(rb"BODY(?:\.PEEK)?\[TEXT|RFC822\.TEXT", re.I)
_FULL_DESC = re.compile(rb"BODY(?:\.PEEK)?\[\]|RFC822(?!\.)", re.I)
_HEADER_LINE = re.compile(
    rb"(?im)^(Subject|From|To|Date|Message-ID|Content-Type|MIME-Version|Received|Return-Path):"
)


def looks_like_rfc822_headers(blob: bytes) -> bool:
    start = (blob or b"").lstrip(b"\r\n")[:2048]
    return bool(_HEADER_LINE.search(start))


def header_and_text_from_fetch(data) -> tuple[bytes, bytes]:
    """Pick HEADER vs TEXT literals by descriptor, not list order.

    imaplib stores each FETCH literal as a (descriptor, payload) tuple.
    Servers may return BODY[TEXT] before BODY[HEADER]; taking parts[0] as
    the header then yields an empty Subject.
    """
    header: bytes | None = None
    text: bytes | None = None
    unlabeled: list[bytes] = []
    for item in data or []:
        if not (isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray))):
            continue
        desc = item[0] if isinstance(item[0], (bytes, bytearray)) else b""
        payload = bytes(item[1])
        if _HEADER_DESC.search(desc):
            header = payload
        elif _TEXT_DESC.search(desc):
            text = payload
        elif _FULL_DESC.search(desc):
            raw = payload
            if b"\r\n\r\n" in raw:
                h, _, t = raw.partition(b"\r\n\r\n")
                return h + b"\r\n\r\n", t
            if b"\n\n" in raw:
                h, _, t = raw.partition(b"\n\n")
                return h + b"\n\n", t
            return raw, b""
        else:
            unlabeled.append(payload)
    if header is None or text is None:
        for payload in unlabeled:
            if looks_like_rfc822_headers(payload):
                if header is None:
                    header = payload
            elif text is None:
                text = payload
    if header is None and text is not None and looks_like_rfc822_headers(text):
        header, text = text, b""
    if header is None and unlabeled:
        header = unlabeled[0]
        if text is None and len(unlabeled) > 1:
            text = unlabeled[1]
    return header or b"", text or b""


def message_from_header_and_text(header: bytes, text: bytes = b"") -> Message:
    raw_header = header
    if not header.endswith(b"\n\n") and not header.endswith(b"\r\n\r\n"):
        header = header.rstrip() + b"\r\n\r\n"
    # policy.default unfolds MIME-encoded / folded headers (e.g. =?UTF-8?B?...?=).
    try:
        msg = email.message_from_bytes(header + text, policy=email.policy.default)
    except Exception:
        msg = email.message_from_bytes(header + text)
    setattr(msg, "_raw_headers", raw_header)
    setattr(msg, "_text_preview", text.decode("utf-8", "ignore") if text else "")
    return msg


def parse_internaldate(value: str | bytes | None) -> float | None:
    """Parse IMAP INTERNALDATE to a POSIX timestamp (device-local wall clock via fromtimestamp)."""
    if not value:
        return None
    raw = value if isinstance(value, (bytes, bytearray)) else str(value).encode("ascii", "replace")
    if b"INTERNALDATE" not in raw.upper():
        raw = b'INTERNALDATE "' + raw.strip().strip(b'"') + b'"'
    tt = imaplib.Internaldate2tuple(raw)
    if tt is None:
        return None
    return time.mktime(tt)


def internaldate_from_fetch(data) -> float | None:
    """Extract INTERNALDATE from an imaplib FETCH response list."""
    for item in data or []:
        parts = item if isinstance(item, tuple) else (item,)
        for part in parts:
            if not isinstance(part, (bytes, bytearray)):
                continue
            ts = parse_internaldate(part)
            if ts is not None:
                return ts
    return None


def fetch_message(m: imaplib.IMAP4, uid: int) -> Message | None:
    typ, data = m.uid("FETCH", str(uid), FETCH_SPEC)
    if typ != "OK":
        return None
    header, text = header_and_text_from_fetch(data)
    if not header and not text:
        return None
    msg = message_from_header_and_text(header, text)
    setattr(msg, "_internaldate_ts", internaldate_from_fetch(data))
    return msg


def supports_idle(m: imaplib.IMAP4) -> bool:
    caps = m.capabilities or ()
    names = [(c.decode() if isinstance(c, bytes) else str(c)).upper() for c in caps]
    return "IDLE" in names


def _tag_bytes(tag) -> bytes:
    return tag if isinstance(tag, bytes) else str(tag).encode("ascii")


def idle_wait(m: imaplib.IMAP4, timeout: float = 60.0, should_stop=None) -> bool:
    """Block in IMAP IDLE until the mailbox may have changed, or timeout.

    Returns True if the server sent EXISTS/RECENT/EXPUNGE/FETCH, False on
    timeout or should_stop. Raises IdleUnsupported if IDLE is rejected, and
    OSError/imaplib.error on a dropped connection. Always sends DONE if the
    continuation was accepted, so the connection stays usable.
    """
    if timeout <= 0:
        return False
    if not supports_idle(m):
        raise IdleUnsupported("server has no IDLE capability")

    sock = m.socket()
    old_timeout = sock.gettimeout()
    tag = m._new_tag()
    tag_b = _tag_bytes(tag)
    started = False
    changed = False
    try:
        m.send(tag_b + b" IDLE\r\n")
        sock.settimeout(15.0)
        line = m.readline()
        if not line:
            raise ConnectionError("IMAP connection closed during IDLE")
        if not line.startswith(b"+"):
            # consume a tagged NO/BAD if present
            if line.startswith(tag_b):
                m.tagged_commands.pop(tag, None)
            raise IdleUnsupported(line.decode("utf-8", "replace").strip())
        started = True
        deadline = time.time() + timeout
        while True:
            if should_stop is not None and should_stop():
                break
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            slice_t = min(1.0, remaining)
            sock.settimeout(slice_t)
            try:
                ready, _, _ = select.select([sock], [], [], slice_t)
            except (ValueError, OSError):
                ready = [sock]  # fall through to readline with timeout
            if not ready:
                continue
            try:
                line = m.readline()
            except (TimeoutError, socket.timeout):
                continue
            if not line:
                raise ConnectionError("IMAP connection closed during IDLE")
            u = line.upper()
            if b"EXISTS" in u or b"RECENT" in u or b"EXPUNGE" in u or b"FETCH" in u:
                changed = True
                break
    finally:
        if started:
            try:
                sock.settimeout(15.0)
                m.send(b"DONE\r\n")
                while True:
                    line = m.readline()
                    if not line:
                        break
                    u = line.upper()
                    if b"EXISTS" in u or b"RECENT" in u or b"EXPUNGE" in u or b"FETCH" in u:
                        changed = True
                    if line.startswith(tag_b):
                        break
            except Exception:
                pass
        m.tagged_commands.pop(tag, None)
        try:
            sock.settimeout(old_timeout)
        except Exception:
            pass
    return changed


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
