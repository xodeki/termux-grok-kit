import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from termux_grok import mail


def _env(**kwargs):
    """Build an environ overlay; missing mail keys are cleared."""
    keys = ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "IMAP_HOST", "TERMUX_GROK_ACCOUNTS")
    overlay = {k: "" for k in keys}
    overlay.update(kwargs)
    return overlay


class LoadAccounts(unittest.TestCase):
    def _file(self, directory, text, mode=0o600, name="accounts"):
        path = Path(directory) / name
        path.write_text(text)
        path.chmod(mode)
        return str(path)

    def test_env_only(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, _env(
                GMAIL_ADDRESS="main@example.com",
                GMAIL_APP_PASSWORD="secret",
                HOME=home,
            ), clear=False):
                accts = mail.load_accounts(None)
        self.assertEqual(len(accts), 1)
        self.assertEqual(accts[0].user, "main@example.com")
        self.assertEqual(accts[0].password, "secret")

    def test_auto_default_file_merged_with_env(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / ".config" / "termux-grok"
            cfg.mkdir(parents=True)
            self._file(cfg, "extra@example.com:pw2\nmain@example.com:filepw:imap.example.com\n")
            overlay = _env(
                GMAIL_ADDRESS="Main@example.com",
                GMAIL_APP_PASSWORD="envpw",
                IMAP_HOST="imap.gmail.com",
                HOME=home,
            )
            with patch.dict(os.environ, overlay, clear=False):
                accts = mail.load_accounts(None)
        self.assertEqual(len(accts), 2)
        # Env account stays first; file wins on the same address (case-insensitive).
        self.assertEqual(accts[0].user.lower(), "main@example.com")
        self.assertEqual(accts[0].password, "filepw")
        self.assertEqual(accts[0].host, "imap.example.com")
        self.assertEqual(accts[1].user, "extra@example.com")
        self.assertEqual(accts[1].password, "pw2")

    def test_termux_grok_accounts_env_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._file(tmp, "other@example.com:pw\n", name="custom")
            with patch.dict(os.environ, _env(
                GMAIL_ADDRESS="main@example.com",
                GMAIL_APP_PASSWORD="envpw",
                TERMUX_GROK_ACCOUNTS=path,
            ), clear=False):
                accts = mail.load_accounts(None)
        users = [a.user.lower() for a in accts]
        self.assertEqual(users, ["main@example.com", "other@example.com"])

    def test_explicit_file_also_merges_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._file(tmp, "two@example.com:pw2\n")
            with patch.dict(os.environ, _env(
                GMAIL_ADDRESS="one@example.com",
                GMAIL_APP_PASSWORD="envpw",
            ), clear=False):
                accts = mail.load_accounts(path)
        self.assertEqual([a.user for a in accts], ["one@example.com", "two@example.com"])

    def test_explicit_missing_file_exits(self):
        with patch.dict(os.environ, _env(
            GMAIL_ADDRESS="main@example.com",
            GMAIL_APP_PASSWORD="envpw",
        ), clear=False):
            with self.assertRaises(SystemExit) as ctx:
                mail.load_accounts("/tmp/termux-grok-does-not-exist-accounts")
        self.assertIn("not found", str(ctx.exception))

    def test_open_permissions_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._file(tmp, "a@example.com:pw\n", mode=0o644)
            with patch.dict(os.environ, _env(), clear=False):
                with self.assertRaises(PermissionError) as ctx:
                    mail.load_accounts(path)
            msg = str(ctx.exception)
            self.assertIn("chmod 600", msg)
            self.assertIn("readable by others", msg)
            self.assertIn("0644", msg)

    def test_no_accounts_exits_without_address(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, _env(HOME=home), clear=False):
                with self.assertRaises(SystemExit) as ctx:
                    mail.load_accounts(None)
        self.assertNotIn("@", str(ctx.exception))

    def test_triage_sees_env_account_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._file(tmp, "extra@example.com:pw2\n")
            with patch.dict(os.environ, _env(
                GMAIL_ADDRESS="main@example.com",
                GMAIL_APP_PASSWORD="envpw",
            ), clear=False):
                accts = mail.load_accounts(path)
        self.assertEqual(accts[0].user, "main@example.com")


if __name__ == "__main__":
    unittest.main()
