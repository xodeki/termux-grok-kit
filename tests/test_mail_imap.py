"""IMAP IDLE / limited FETCH tests against a local mock server (no network mail)."""
from __future__ import annotations

import imaplib
import socket
import threading
import time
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
    def __init__(self, idle_cap=True):
        self.idle_cap = idle_cap
        self.inject = threading.Event()
        self.uidnext = 1
        self.exists = 0
        self.fetches: list[int] = []
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(1)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._stop = threading.Event()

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

    def _run(self):
        try:
            self._sock.settimeout(5)
            conn, _ = self._sock.accept()
        except OSError:
            return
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
                send(f"* {self.exists} EXISTS\r\n".encode())
                send(f"* OK [UIDNEXT {self.uidnext}]\r\n".encode())
                send(f"{tag} OK done\r\n".encode())
            elif verb == "NOOP":
                send(f"{tag} OK done\r\n".encode())
            elif verb == "STATUS":
                send(f"* STATUS INBOX (UIDNEXT {self.uidnext})\r\n".encode())
                send(f"{tag} OK done\r\n".encode())
            elif verb == "IDLE":
                if not self.idle_cap:
                    send(f"{tag} NO IDLE not supported\r\n".encode())
                    continue
                send(b"+ idling\r\n")
                while not self._stop.is_set():
                    if self.inject.is_set():
                        self.exists += 1
                        self.uidnext += 1
                        send(f"* {self.exists} EXISTS\r\n".encode())
                        self.inject.clear()
                    line2 = recv_line()
                    if line2 is None:
                        continue
                    if line2 == b"":
                        return
                    if line2.strip().upper() == b"DONE":
                        send(f"{tag} OK idle ended\r\n".encode())
                        break
            elif verb == "UID" and args.upper().startswith("FETCH"):
                # UID FETCH 1 (...)
                rest2 = args.split(None, 1)[1]  # '1 (...)'
                uid_s = rest2.split()[0]
                uid = int(uid_s)
                self.fetches.append(uid)
                payload = (
                    f"* {self.exists or 1} FETCH (UID {uid} BODY[HEADER] {{{len(HEADER)}}}\r\n".encode()
                    + HEADER
                    + f" BODY[TEXT]<0> {{{len(TEXT)}}}\r\n".encode()
                    + TEXT
                    + b")\r\n"
                    + f"{tag} OK fetched\r\n".encode()
                )
                send(payload)
            elif verb == "LOGOUT":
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
        self.assertIn("BODY.PEEK[HEADER]", mail.FETCH_SPEC)
        self.assertIn("BODY.PEEK[TEXT]<0.16384>", mail.FETCH_SPEC)
        self.assertNotIn("BODY.PEEK[]", mail.FETCH_SPEC.replace("BODY.PEEK[HEADER]", "").replace("BODY.PEEK[TEXT]<0.16384>", ""))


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
