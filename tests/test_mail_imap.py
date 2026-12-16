"""IMAP IDLE / limited FETCH tests against a local mock server (no network mail)."""
from __future__ import annotations

import os
import time

# These tests compare clock strings in the user's device zone (Asia/Tokyo), so pin it
# regardless of the machine's timezone (GitHub runners are UTC).
os.environ["TZ"] = "Asia/Tokyo"
time.tzset()

import imaplib
import socket
import threading
import unittest

from termux_grok import mail
from email.header import Header
from termux_grok.otp import format_timing_report, warmup_termux_api


HEADER = (
    b"From: sender@example.com\r\n"
    b"Subject: Your code 123456\r\n"
    b"Date: Sun, 06 Dec 2026 06:03:47 +0900\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"\r\n"
)
TEXT = b"Your verification code is 123456\r\n"


class MockIMAPServer:
    def __init__(self, idle_cap=True, text_first=False):
        self.idle_cap = idle_cap
        self.text_first = text_first
        self.inject = threading.Event()
        self.uidnext = 1
        self.exists = 0
        self.fetches: list[int] = []
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._stop = threading.Event()
        self.lock = threading.Lock()
        self.internaldate = "06-Dec-2026 06:03:47 +0900"
        self.status_calls = 0
        self.noop_calls = 0
        self.search_calls = 0
        self.examine_calls = 0
        self.status_cached = False
        self._status_view = 1
        # Optional behaviours for latency tests (off by default):
        self.status_always_stale = False  # STATUS UIDNEXT never moves past its first value
        self.noop_reports_exists = True   # NOOP answers with the current `* n EXISTS`
        self.logout_delay = 0.0          # slow LOGOUT reply
        self.push_on_silent_add = False  # silent_add() also pushes EXISTS to IDLE sessions
        self.fetch_hidden = False        # UID FETCH finds nothing (message not readable yet)
        self._idle_conns: list = []

    def start(self):
        self._thread.start()
        return self

    def close(self):
        self._stop.set()
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass

    def silent_add(self):
        """A new message is in the mailbox, but no untagged EXISTS is pushed (IDLE stays asleep)."""
        with self.lock:
            self.exists += 1
            self.uidnext += 1
            # STATUS cache stays stale unless a cache-busting command runs.
            conns = list(self._idle_conns) if self.push_on_silent_add else []
            exists = self.exists
        for c in conns:
            try:
                c.sendall(f"* {exists} EXISTS\r\n".encode())
            except OSError:
                pass

    def _run(self):
        try:
            self._sock.settimeout(0.2)
        except OSError:
            return
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_conn, args=(conn,), daemon=True).start()

    def _serve_conn(self, conn: socket.socket):
        try:
            self._handle(conn)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _handle(self, conn: socket.socket):
        buf = b""

        def recv_line() -> bytes | None:
            nonlocal buf
            while b"\n" not in buf:
                conn.settimeout(0.1)
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    return None
                if not chunk:
                    return b""
                buf += chunk
            line, buf = buf.split(b"\n", 1)
            return line + b"\n"

        def send(data: bytes):
            conn.sendall(data)

        caps = "IMAP4rev1 AUTH=PLAIN" + (" IDLE" if self.idle_cap else "")
        send(f"* OK [CAPABILITY {caps}] ready\r\n".encode())
        # Welcome CAPABILITY in brackets may need the word CAPABILITY
        # Rewind: send a proper greeting (already sent). If imaplib missed IDLE,
        # it will issue CAPABILITY after login.

        # The first greeting was wrong format. imaplib looks for [CAPABILITY ...].
        # Too late to resend welcome. We'll rely on post-login CAPABILITY.
        # Actually we already sent "* OK [IMAP4rev1 ...] ready" without the
        # CAPABILITY keyword. Fix: close and use a correct greeting by having
        # started correctly. See start() — we'll fix greeting below if needed.

        while not self._stop.is_set():
            line = recv_line()
            if line == b"":
                break
            if line is None:
                continue
            raw = line.decode("utf-8", "replace").rstrip("\r\n")
            if not raw:
                continue
            if raw.upper() == "DONE":
                # DONE without tag should only happen inside IDLE (handled there).
                continue
            bits = raw.split(" ", 1)
            tag, rest = bits[0], bits[1] if len(bits) > 1 else ""
            verb = (rest.split(" ", 1)[0] if rest else "").upper()
            args = rest[len(verb):].strip() if rest else ""

            if verb == "CAPABILITY":
                send(f"* CAPABILITY {caps}\r\n".encode())
                send(f"{tag} OK done\r\n".encode())
            elif verb == "LOGIN":
                send(f"* CAPABILITY {caps}\r\n".encode())
                send(f"{tag} OK logged in\r\n".encode())
            elif verb in ("SELECT", "EXAMINE"):
                with self.lock:
                    if verb == "EXAMINE":
                        self.examine_calls += 1
                    exists = self.exists
                    nxt = self.uidnext
                    self._status_view = nxt
                send(f"* {exists} EXISTS\r\n".encode())
                send(f"* OK [UIDNEXT {nxt}]\r\n".encode())
                send(f"{tag} OK done\r\n".encode())
            elif verb == "NOOP":
                with self.lock:
                    self.noop_calls += 1
                    exists = self.exists
                    nxt = self.uidnext
                    self._status_view = nxt
                    report = self.noop_reports_exists
                if report:
                    send(f"* {exists} EXISTS\r\n".encode())
                send(f"{tag} OK done\r\n".encode())
            elif verb == "STATUS":
                with self.lock:
                    self.status_calls += 1
                    nxt = self._status_view if (self.status_cached or self.status_always_stale) else self.uidnext
                send(f"* STATUS INBOX (UIDNEXT {nxt})\r\n".encode())
                send(f"{tag} OK done\r\n".encode())
            elif verb == "IDLE":
                if not self.idle_cap:
                    send(f"{tag} NO IDLE not supported\r\n".encode())
                    continue
                send(b"+ idling\r\n")
                with self.lock:
                    self._idle_conns.append(conn)
                while not self._stop.is_set():
                    if self.inject.is_set():
                        with self.lock:
                            self.exists += 1
                            self.uidnext += 1
                            exists = self.exists
                            self.inject.clear()
                        send(f"* {exists} EXISTS\r\n".encode())
                    line2 = recv_line()
                    if line2 is None:
                        continue
                    if line2 == b"":
                        return
                    if line2.strip().upper() == b"DONE":
                        send(f"{tag} OK idle ended\r\n".encode())
                        break
            elif verb == "UID" and args.upper().startswith("SEARCH"):
                # UID SEARCH UID 5:*  (or SEARCH UID 5:*)
                self.search_calls += 1
                start_uid, end_uid = 1, 2**31 - 1
                upper = args.upper()
                import re as _re
                mrange = _re.search(r"UID\s+(\d+)(?::(\d+|\*))?", upper)
                if mrange:
                    start_uid = int(mrange.group(1))
                    if mrange.group(2) and mrange.group(2) != "*":
                        end_uid = int(mrange.group(2))
                with self.lock:
                    low = self.uidnext - self.exists
                    high = self.uidnext - 1
                    self._status_view = self.uidnext
                found = [u for u in range(max(low, start_uid), high + 1) if u <= end_uid] if high >= low else []
                body = " ".join(str(u) for u in found)
                send(f"* SEARCH {body}\r\n".encode() if body else b"* SEARCH\r\n")
                send(f"{tag} OK done\r\n".encode())
            elif verb == "UID" and args.upper().startswith("FETCH"):
                # UID FETCH 1 (...)
                rest2 = args.split(None, 1)[1]  # '1 (...)'
                uid_s = rest2.split()[0]
                uid = int(uid_s)
                self.fetches.append(uid)
                if self.fetch_hidden:
                    send(f"{tag} OK fetched\r\n".encode())
                    continue
                with self.lock:
                    exists = self.exists or 1
                    idate = f'INTERNALDATE "{self.internaldate}" '
                if self.text_first:
                    payload = (
                        f"* {exists} FETCH (UID {uid} {idate}BODY[TEXT]<0> {{{len(TEXT)}}}\r\n".encode()
                        + TEXT
                        + f" BODY[HEADER] {{{len(HEADER)}}}\r\n".encode()
                        + HEADER
                        + b")\r\n"
                        + f"{tag} OK fetched\r\n".encode()
                    )
                else:
                    payload = (
                        f"* {exists} FETCH (UID {uid} {idate}BODY[HEADER] {{{len(HEADER)}}}\r\n".encode()
                        + HEADER
                        + f" BODY[TEXT]<0> {{{len(TEXT)}}}\r\n".encode()
                        + TEXT
                        + b")\r\n"
                        + f"{tag} OK fetched\r\n".encode()
                    )
                send(payload)
            elif verb == "LOGOUT":
                if self.logout_delay:
                    time.sleep(self.logout_delay)
                send(b"* BYE\r\n")
                send(f"{tag} OK done\r\n".encode())
                return
            else:
                send(f"{tag} BAD unknown {verb}\r\n".encode())


# Fix greeting: include CAPABILITY keyword so imaplib records IDLE immediately.
# Patch _handle's first send — easiest to correct in the class by editing the string.

def _connect(port: int) -> imaplib.IMAP4:
    m = imaplib.IMAP4("127.0.0.1", port)
    typ, _ = m.login("user", "pass")
    if typ != "OK":
        raise AssertionError("login failed")
    typ, _ = m.select("INBOX", readonly=True)
    if typ != "OK":
        raise AssertionError("select failed")
    return m


class FetchHelpers(unittest.TestCase):
    def test_fetch_literals(self):
        data = [
            (b"1 FETCH (UID 2 BODY[HEADER] {12}", b"Subject: x\r\n"),
            b" BODY[TEXT]<0> {5}",
            (b"", b"hello"),
            b")",
        ]
        self.assertEqual(mail.fetch_literals(data), [b"Subject: x\r\n", b"hello"])

    def test_message_and_extract(self):
        msg = mail.message_from_header_and_text(HEADER, TEXT)
        self.assertEqual(mail.subject_of(msg), "Your code 123456")
        self.assertEqual(mail.extract_code(mail.subject_of(msg), mail.body_text(msg)), "123456")
        self.assertIn("06:03:47", msg.get("Date", ""))

    def test_encoded_subject(self):
        enc = Header("認証コード", "utf-8").encode()
        header = (
            b"From: sender@example.com\r\n"
            + f"Subject: {enc}\r\n".encode()
            + b"Date: Sun, 06 Dec 2026 06:03:47 +0900\r\n\r\n"
        )
        msg = mail.message_from_header_and_text(header, b"Your verification code is 123456\n")
        self.assertEqual(mail.subject_of(msg), "認証コード")
        self.assertEqual(mail.extract_code(mail.subject_of(msg), mail.body_text(msg)), "123456")

    def test_folded_encoded_subject(self):
        p1 = Header("認証コード", "utf-8").encode()
        p2 = Header("のお知らせ", "utf-8").encode()
        header = (
            b"From: sender@example.com\r\n"
            + f"Subject: {p1}\r\n {p2}\r\n".encode()
            + b"Date: Sun, 06 Dec 2026 06:03:47 +0900\r\n\r\n"
        )
        msg = mail.message_from_header_and_text(header, b"code 654321")
        self.assertEqual(mail.subject_of(msg), "認証コードのお知らせ")
        # even if the parsed Subject header were missing, raw-bytes fallback works
        msg.get = lambda *a, **k: ""  # type: ignore
        self.assertEqual(mail.subject_of(msg), "認証コードのお知らせ")

    def test_utf8_raw_subject(self):
        header = (
            "From: sender@example.com\r\n"
            "Subject: 認証コード\r\n"
            "Date: Sun, 06 Dec 2026 06:03:47 +0900\r\n\r\n"
        ).encode()
        msg = mail.message_from_header_and_text(header, b"hi")
        self.assertEqual(mail.subject_of(msg), "認証コード")

    def test_fetch_spec_is_limited_peek(self):
        self.assertIn("INTERNALDATE", mail.FETCH_SPEC)
        self.assertIn("BODY.PEEK[HEADER]", mail.FETCH_SPEC)
        self.assertIn("BODY.PEEK[TEXT]<0.16384>", mail.FETCH_SPEC)
        self.assertNotIn("BODY.PEEK[]", mail.FETCH_SPEC.replace("BODY.PEEK[HEADER]", "").replace("BODY.PEEK[TEXT]<0.16384>", ""))



    def test_two_literals_text_first_keeps_subject(self):
        # Realistic imaplib UID FETCH data: TEXT literal arrives before HEADER.
        subject = "【ポケモンセンターオンライン】認証コードのお知らせ"
        enc = Header(subject, "utf-8").encode()
        header = (
            b"From: Pokemon Center <alerts@example.com>\r\n"
            + f"Subject: {enc}\r\n".encode()
            + b"Date: Sun, 06 Dec 2026 06:03:47 +0900\r\n\r\n"
        )
        text = b"Your verification code is 838119\r\n"
        data = [
            (b"1 (UID 1 BODY[TEXT]<0> {%d}" % len(text), text),
            (b" BODY[HEADER] {%d}" % len(header), header),
            b")",
        ]
        # The old parts[0]-is-header approach would treat the body as headers.
        self.assertFalse(mail.looks_like_rfc822_headers(text))
        h, t = mail.header_and_text_from_fetch(data)
        self.assertEqual(h, header)
        self.assertEqual(t, text)
        msg = mail.message_from_header_and_text(h, t)
        self.assertEqual(mail.subject_of(msg), subject)
        self.assertEqual(mail.extract_code(mail.subject_of(msg), mail.body_text(msg)), "838119")

    def test_header_fields_descriptor_text_first(self):
        header = b"From: Shop <n@ex.com>\r\nSubject: code 111222\r\n\r\n"
        text = b"hello\r\n"
        data = [
            (b"1 (UID 1 BODY[TEXT]<0> {%d}" % len(text), text),
            (b" BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {%d}" % len(header), header),
            b")",
        ]
        h, t = mail.header_and_text_from_fetch(data)
        msg = mail.message_from_header_and_text(h, t)
        self.assertEqual(mail.subject_of(msg), "code 111222")
        self.assertEqual(t, text)

    def test_format_sender_masks_and_hides_own_account(self):
        self.assertEqual(mail.mask_email("alice@example.com"), "a***@example.com")
        self.assertEqual(
            mail.format_sender("Pokemon Center <alerts@pokemon.co.jp>"),
            "Pokemon Center (pokemon.co.jp)",
        )
        self.assertNotIn("@", mail.format_sender("Pokemon Center <alerts@pokemon.co.jp>"))
        self.assertEqual(mail.format_sender("alerts@pokemon.co.jp"), "a***@pokemon.co.jp")
        self.assertEqual(
            mail.format_sender("user@example.com", own_addresses=["user@example.com"]),
            "example.com",
        )
        shown = mail.format_sender("Me <user@example.com>", own_addresses=["user@example.com"])
        self.assertNotIn("user@example.com", shown)
        self.assertIn("example.com", shown)


class IdleAndFetch(unittest.TestCase):
    def _serve(self, idle_cap=True) -> MockIMAPServer:
        # correct greeting in _handle — monkeypatch first send by wrapping start
        srv = MockIMAPServer(idle_cap=idle_cap)
        orig = srv._handle

        def handle(conn):
            # Prepend is hard; instead patch by replacing greeting in the bound method.
            # We overwrite _handle's greeting by sending after accept in a wrapper:
            return orig(conn)

        srv._handle = handle
        srv.start()
        return srv

    def test_idle_wakes_on_exists_then_fetches_only_new_uid(self):
        srv = self._serve()
        self.addCleanup(srv.close)
        time.sleep(0.05)
        m = _connect(srv.port)
        self.addCleanup(lambda: m.logout())
        self.assertTrue(mail.supports_idle(m))
        self.assertEqual(mail.uidnext(m), 1)

        def inject_soon():
            time.sleep(0.15)
            srv.inject.set()

        threading.Thread(target=inject_soon, daemon=True).start()
        t0 = time.time()
        woke = mail.idle_wait(m, timeout=5.0)
        elapsed = time.time() - t0
        self.assertTrue(woke, "IDLE should return True after EXISTS")
        self.assertLess(elapsed, 2.0, f"IDLE should wake quickly, took {elapsed:.2f}s")
        nxt = mail.uidnext(m)
        self.assertEqual(nxt, 2)
        msg = mail.fetch_message(m, 1)
        self.assertIsNotNone(msg)
        self.assertEqual(mail.extract_code(mail.subject_of(msg), mail.body_text(msg)), "123456")
        self.assertEqual(srv.fetches, [1])

    def test_idle_timeout_then_connection_still_works(self):
        srv = self._serve()
        self.addCleanup(srv.close)
        time.sleep(0.05)
        m = _connect(srv.port)
        self.addCleanup(lambda: m.logout())
        t0 = time.time()
        woke = mail.idle_wait(m, timeout=1.2)
        self.assertFalse(woke)
        self.assertGreaterEqual(time.time() - t0, 1.0)
        self.assertEqual(mail.uidnext(m), 1)

    def test_idle_unsupported_raises(self):
        srv = self._serve(idle_cap=False)
        self.addCleanup(srv.close)
        time.sleep(0.05)
        m = _connect(srv.port)
        self.addCleanup(lambda: m.logout())
        self.assertFalse(mail.supports_idle(m))
        with self.assertRaises(mail.IdleUnsupported):
            mail.idle_wait(m, timeout=2.0)

    def test_fetch_message_text_first_via_imaplib(self):
        srv = MockIMAPServer(idle_cap=True, text_first=True)
        srv.exists = 1
        srv.uidnext = 2
        srv.start()
        self.addCleanup(srv.close)
        time.sleep(0.05)
        m = _connect(srv.port)
        self.addCleanup(lambda: m.logout())
        typ, data = m.uid("FETCH", "1", mail.FETCH_SPEC)
        self.assertEqual(typ, "OK")
        literals_desc = [item[0] for item in data if isinstance(item, tuple)]
        self.assertTrue(any(b"BODY[TEXT]" in d for d in literals_desc), literals_desc)
        self.assertTrue(any(b"BODY[HEADER]" in d for d in literals_desc), literals_desc)
        # First literal must be TEXT in this server mode — the bug used parts[0] as header.
        first_desc = literals_desc[0]
        self.assertIn(b"BODY[TEXT]", first_desc)
        msg = mail.fetch_message(m, 1)
        self.assertIsNotNone(msg)
        self.assertEqual(mail.subject_of(msg), "Your code 123456")
        self.assertEqual(mail.extract_code(mail.subject_of(msg), mail.body_text(msg)), "123456")

    def test_fetch_message_reads_internaldate(self):
        srv = self._serve()
        srv.exists = 1
        srv.uidnext = 2
        srv.internaldate = "06-Dec-2026 07:01:15 +0900"
        self.addCleanup(srv.close)
        time.sleep(0.05)
        m = _connect(srv.port)
        self.addCleanup(lambda: m.logout())
        msg = mail.fetch_message(m, 1)
        self.assertIsNotNone(msg)
        ts = getattr(msg, "_internaldate_ts", None)
        self.assertIsNotNone(ts)
        from datetime import datetime, timezone, timedelta
        local = datetime.fromtimestamp(ts)
        self.assertEqual(local.strftime("%H:%M:%S"), "07:01:15")
        # Date header is still 06:03:47 +0900 in HEADER fixture
        self.assertIn("06:03:47", msg.get("Date", ""))

    def test_hybrid_poll_detects_when_idle_is_silent(self):
        from termux_grok import otp
        srv = self._serve()
        self.addCleanup(srv.close)
        time.sleep(0.05)

        def opener(acct, mailbox):
            return _connect(srv.port)

        def add_soon():
            time.sleep(0.2)
            srv.silent_add()

        threading.Thread(target=add_soon, daemon=True).start()
        t0 = time.time()
        res = otp.wait_for_code(
            [mail.Account("user", "pass", "127.0.0.1")],
            timeout=5.0,
            poll=0.15,
            mode="hybrid",
            opener=opener,
        )
        elapsed = time.time() - t0
        self.assertIsNotNone(res)
        self.assertEqual(res["code"], "123456")
        self.assertIsNotNone(res.get("internaldate"))
        self.assertLess(elapsed, 2.0, f"hybrid should notice via STATUS, took {elapsed:.2f}s")
        self.assertGreaterEqual(srv.status_calls, 1)
        # IDLE was not pushed an EXISTS; poll won.
        self.assertFalse(srv.inject.is_set())

    def test_idle_mode_waits_without_exists(self):
        from termux_grok import otp
        srv = self._serve()
        self.addCleanup(srv.close)
        time.sleep(0.05)

        def opener(acct, mailbox):
            return _connect(srv.port)

        def add_soon():
            time.sleep(0.15)
            srv.silent_add()  # no EXISTS; pure IDLE should not see it quickly

        threading.Thread(target=add_soon, daemon=True).start()
        t0 = time.time()
        res = otp.wait_for_code(
            [mail.Account("user", "pass", "127.0.0.1")],
            timeout=0.8,
            poll=0.15,
            mode="idle",
            opener=opener,
        )
        elapsed = time.time() - t0
        # Without EXISTS, IDLE should time out (the point of comparing --mode idle).
        self.assertIsNone(res)
        self.assertGreaterEqual(elapsed, 0.6)

    def _hybrid(self, srv, poll_method, timeout=5.0, poll=0.15):
        from termux_grok import otp

        def opener(acct, mailbox):
            return _connect(srv.port)

        def add_soon():
            time.sleep(0.2)
            srv.silent_add()

        threading.Thread(target=add_soon, daemon=True).start()
        t0 = time.time()
        res = otp.wait_for_code(
            [mail.Account("user", "pass", "127.0.0.1")],
            timeout=timeout,
            poll=poll,
            mode="hybrid",
            poll_method=poll_method,
            opener=opener,
        )
        return res, time.time() - t0

    def test_hybrid_noop_detects_when_status_is_cached(self):
        srv = self._serve()
        srv.status_cached = True
        self.addCleanup(srv.close)
        time.sleep(0.05)
        res, elapsed = self._hybrid(srv, "noop")
        self.assertIsNotNone(res)
        self.assertEqual(res["code"], "123456")
        self.assertEqual(res.get("detected_via"), "poll")
        self.assertLess(elapsed, 2.0, f"noop should beat cached STATUS, took {elapsed:.2f}s")
        self.assertGreaterEqual(srv.noop_calls, 1)

    def test_hybrid_status_misses_cached_uidnext(self):
        srv = self._serve()
        srv.status_cached = True
        self.addCleanup(srv.close)
        time.sleep(0.05)
        res, elapsed = self._hybrid(srv, "status", timeout=0.8, poll=0.15)
        self.assertIsNone(res, "STATUS-only should not see a cached UIDNEXT")
        self.assertGreaterEqual(elapsed, 0.6)

    def test_hybrid_examine_detects_when_status_is_cached(self):
        srv = self._serve()
        srv.status_cached = True
        self.addCleanup(srv.close)
        time.sleep(0.05)
        res, elapsed = self._hybrid(srv, "examine")
        self.assertIsNotNone(res)
        self.assertEqual(res["code"], "123456")
        self.assertEqual(res.get("detected_via"), "poll")
        self.assertLess(elapsed, 2.0)
        self.assertGreaterEqual(srv.examine_calls, 1)

    def test_parse_search_uids(self):
        self.assertEqual(mail.parse_search_uids([b"5 6 7"]), [5, 6, 7])
        self.assertEqual(mail.parse_search_uids([b"", None, b"12"]), [12])
        self.assertEqual(mail.parse_search_uids([None]), [])

    def test_warmup_missing_binary_is_silent(self):
        # Must not raise if termux-battery-status is absent (this Linux box).
        # Must not touch the clipboard.
        warmup_termux_api(timeout=1.0)

    def test_printed_timing_line(self):
        lines = format_timing_report(
            started_at=1000.0,
            received_at=1046.03,
            finished_at=1046.20,
            printed_s=0.01,
            copy_s=0.15,
        )
        self.assertIn("printed in 0.01s", lines)
        self.assertIn("copied in 0.15s", lines)
        # report still has no addresses
        self.assertTrue(all("@" not in l for l in lines))


if __name__ == "__main__":
    unittest.main()
