"""otp: IMAP login rejection and connection trouble must not fail silently."""
from __future__ import annotations

import imaplib
import io
import socket
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from termux_grok import mail, otp
from termux_grok.cli import build_parser, cmd_otp

PW = "dummy-app-password-xyz"


def acct(user="user@example.com", pw=PW):
    return mail.Account(user, pw, "127.0.0.1")


class PlainServer:
    """Tiny plain-text IMAP server: LOGIN is rejected or accepted."""

    def __init__(self, reject=True, reject_users=None):
        self.reject = reject
        self.reject_users = reject_users or set()
        self.logins = 0
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def close(self):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass

    def _run(self):
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            conn.sendall(b"* OK ready\r\n")
            buf = b""
            while not self._stop.is_set():
                conn.settimeout(0.2)
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    parts = line.decode().strip().split(" ", 2)
                    tag, verb = parts[0], (parts[1].upper() if len(parts) > 1 else "")
                    args = parts[2] if len(parts) > 2 else ""
                    if verb == "LOGIN":
                        self.logins += 1
                        user = args.split(" ")[0].strip('"')
                        if self.reject or user in self.reject_users:
                            conn.sendall(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)\r\n".encode())
                        else:
                            conn.sendall(f"{tag} OK logged in\r\n".encode())
                    elif verb in ("SELECT", "EXAMINE"):
                        conn.sendall(b"* 0 EXISTS\r\n* OK [UIDNEXT 1]\r\n" + f"{tag} OK done\r\n".encode())
                    elif verb == "STATUS":
                        conn.sendall(b"* STATUS INBOX (UIDNEXT 1)\r\n" + f"{tag} OK done\r\n".encode())
                    elif verb == "NOOP":
                        conn.sendall(b"* 0 EXISTS\r\n" + f"{tag} OK done\r\n".encode())
                    elif verb == "CAPABILITY":
                        conn.sendall(b"* CAPABILITY IMAP4rev1\r\n" + f"{tag} OK done\r\n".encode())
                    elif verb == "LOGOUT":
                        conn.sendall(b"* BYE\r\n" + f"{tag} OK done\r\n".encode())
                        return
                    else:
                        conn.sendall(f"{tag} OK done\r\n".encode())
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def plain_opener(port):
    def opener(a, mailbox):
        m = imaplib.IMAP4("127.0.0.1", port)
        try:
            m.login(a.user, a.password)
        except imaplib.IMAP4.error as e:
            if mail.is_auth_error(e):
                raise mail.MailAuthError(str(e)) from None
            raise
        m.select("INBOX", readonly=True)
        setattr(m, "_mailbox", mailbox)
        return m
    return opener


class ConnectClassification(unittest.TestCase):
    def test_rejected_login_raises_mail_auth_error_without_password(self):
        srv = PlainServer(reject=True)
        self.addCleanup(srv.close)
        with patch("imaplib.IMAP4_SSL", side_effect=lambda host: imaplib.IMAP4("127.0.0.1", srv.port)):
            with self.assertRaises(mail.MailAuthError) as ctx:
                mail.connect(acct())
        self.assertIn("AUTHENTICATIONFAILED", str(ctx.exception))
        self.assertNotIn(PW, str(ctx.exception))

    def test_is_auth_error(self):
        self.assertTrue(mail.is_auth_error(imaplib.IMAP4.error("NO")))
        self.assertFalse(mail.is_auth_error(imaplib.IMAP4.abort("bye")))
        self.assertFalse(mail.is_auth_error(OSError("net")))


class WatchBehaviour(unittest.TestCase):
    def test_single_account_rejected_stops_quickly(self):
        srv = PlainServer(reject=True)
        self.addCleanup(srv.close)
        h = otp.WatchHealth([acct()], stream=io.StringIO())
        t0 = time.time()
        res = otp.wait_for_code([acct()], timeout=20, poll=0.1, opener=plain_opener(srv.port), health=h)
        self.assertIsNone(res)
        self.assertLess(time.time() - t0, 5)
        self.assertTrue(h.all_auth_failed)
        err = h.stream.getvalue()
        self.assertIn("IMAP login rejected for u***@example.com", err)
        self.assertNotIn("user@example.com", err)
        self.assertIn("エラー", err)
        self.assertIn("アプリパスワード", err)
        self.assertNotIn(PW, err)
        self.assertEqual(err.count("IMAP login rejected"), 1)  # hybrid = 2 watchers, reported once

    def test_one_rejected_account_does_not_stop_the_other(self):
        srv = PlainServer(reject=False, reject_users={"bad@example.com"})
        self.addCleanup(srv.close)
        good, bad = acct("good@example.com"), acct("bad@example.com")
        h = otp.WatchHealth([good, bad], stream=io.StringIO())
        t0 = time.time()
        res = otp.wait_for_code([good, bad], timeout=1.5, poll=0.1, opener=plain_opener(srv.port), health=h)
        self.assertIsNone(res)
        self.assertGreaterEqual(time.time() - t0, 1.3)  # waited for the good account
        self.assertFalse(h.all_auth_failed)
        self.assertIn("b***@example.com", h.stream.getvalue())
        self.assertNotIn("bad@example.com", h.stream.getvalue())
        self.assertNotIn("rejected for g***@example.com", h.stream.getvalue())
        self.assertNotIn("good@example.com", h.stream.getvalue())
        self.assertNotIn("cannot connect", h.stream.getvalue())

    def test_network_error_retries_and_warns_once(self):
        calls = []

        def opener(a, mailbox):
            calls.append(1)
            raise ConnectionRefusedError("refused")

        h = otp.WatchHealth([acct()], stream=io.StringIO())
        res = otp.wait_for_code([acct()], timeout=2.5, poll=0.1, mode="poll", opener=opener, health=h)
        self.assertIsNone(res)
        self.assertGreaterEqual(len(calls), 2)
        err = h.stream.getvalue()
        self.assertEqual(err.count("warning: cannot connect"), 1)
        self.assertIn("ConnectionRefusedError", err)
        self.assertIn("警告", err)
        self.assertFalse(h.all_auth_failed)

    def test_short_network_blip_is_not_warned(self):
        n = []

        def opener(a, mailbox):
            n.append(1)
            raise ConnectionRefusedError("refused")

        h = otp.WatchHealth([acct()], stream=io.StringIO())
        otp.wait_for_code([acct()], timeout=1.2, poll=0.1, mode="poll", opener=opener, health=h)
        if len(n) < otp.NET_WARN_AFTER:
            self.assertEqual(h.stream.getvalue(), "")


def run_cli(accounts, wait_side_effect=None, extra=()):
    args = build_parser().parse_args(["otp", "--no-type", "--no-vibrate", *extra])
    out, err = io.StringIO(), io.StringIO()

    def fake_wait(accs, **kw):
        h = kw["health"]
        for a in accs:
            h.failed(a, mail.MailAuthError("[AUTHENTICATIONFAILED] Invalid credentials"))
        return None

    with patch("termux_grok.mail.load_accounts", return_value=accounts), \
         patch("termux_grok.otp.wait_for_code", side_effect=wait_side_effect or fake_wait):
        with redirect_stdout(out), redirect_stderr(err):
            rc = cmd_otp(args)
    return rc, out.getvalue(), err.getvalue()


class CliExit(unittest.TestCase):
    def test_all_rejected_exits_2_with_message(self):
        rc, out, err = run_cli([acct()])
        self.assertEqual(rc, 2)
        self.assertIn("stopped: IMAP login was rejected", err)
        self.assertNotIn("timeout: no code received", err)
        self.assertNotIn(PW, err + out)

    def test_all_rejected_is_reported_even_with_quiet(self):
        rc, out, err = run_cli([acct()], extra=("--quiet",))
        self.assertEqual(rc, 2)
        self.assertIn("IMAP login rejected", err)

    def test_plain_timeout_still_exits_1(self):
        rc, out, err = run_cli([acct()], wait_side_effect=lambda accs, **kw: None)
        self.assertEqual(rc, 1)
        self.assertIn("timeout: no code received", err)


if __name__ == "__main__":
    unittest.main()
