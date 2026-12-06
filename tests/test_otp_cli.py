import io
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from termux_grok.cli import _try_type_digits, build_parser, cmd_otp


CODE = "150737"


def parse(*args):
    return build_parser().parse_args(["otp", *args])


class OtpFlagDefaults(unittest.TestCase):
    def test_defaults_type_and_vibrate_on_copy_off(self):
        a = parse()
        self.assertTrue(a.type)
        self.assertTrue(a.vibrate)
        self.assertFalse(a.copy)
        self.assertFalse(a.quiet)

    def test_no_type_no_vibrate(self):
        a = parse("--no-type", "--no-vibrate")
        self.assertFalse(a.type)
        self.assertFalse(a.vibrate)
        self.assertFalse(a.copy)

    def test_copy_toggle(self):
        self.assertTrue(parse("--copy").copy)
        self.assertFalse(parse("--no-copy").copy)

    def test_mode_and_mailbox_defaults(self):
        a = parse()
        self.assertEqual(a.mode, "hybrid")
        self.assertEqual(a.mailbox, "INBOX")
        self.assertEqual(a.poll_method, "noop")
        a = parse("--mode", "idle", "--mailbox", "[Gmail]/All Mail", "--poll-method", "examine")
        self.assertEqual(a.mode, "idle")
        self.assertEqual(a.mailbox, "[Gmail]/All Mail")
        self.assertEqual(a.poll_method, "examine")

    def test_explicit_type_and_vibrate_stay_on(self):
        a = parse("--type", "--vibrate")
        self.assertTrue(a.type)
        self.assertTrue(a.vibrate)


class FakeRish:
    def __init__(self):
        self.typed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def type_digits(self, digits):
        self.typed.append(digits)

    def close(self):
        pass


class BoomRish:
    def __enter__(self):
        raise RuntimeError("rish exploded")

    def __exit__(self, *exc):
        return False


def _result(now=None):
    ts = time.time() if now is None else now
    return {
        "code": CODE,
        "account": "user@example.com",
        "subject": "Your code",
        "from_header": "Pokemon Center <alerts@pokemon.co.jp>",
        "received_at": ts,
        "date": "",
    }


def _run_otp(*cli_args, available=False, rish_cls=None, copy_impl=None):
    args = parse(*cli_args)
    stdout, stderr = io.StringIO(), io.StringIO()
    with patch("termux_grok.mail.load_accounts", return_value=[SimpleNamespace(user="user@example.com")]), \
         patch("termux_grok.otp.wait_for_code", return_value=_result()), \
         patch("termux_grok.otp.vibrate") as vibrate, \
         patch("termux_grok.otp.copy_to_clipboard", side_effect=copy_impl or (lambda c, timeout=20: None)), \
         patch("termux_grok.otp.warmup_termux_api"), \
         patch("termux_grok.shizuku.available", return_value=available), \
         patch("termux_grok.shizuku.Rish", rish_cls or FakeRish):
        with redirect_stdout(stdout), redirect_stderr(stderr):
            rc = cmd_otp(args)
    return rc, stdout.getvalue(), stderr.getvalue(), vibrate


class OtpTypeFallback(unittest.TestCase):
    def test_missing_rish_warns_skips_typing_still_vibrates(self):
        rc, out, err, vibrate = _run_otp(available=False)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), CODE)
        self.assertIn("rish not found; skipped typing (use --no-type to silence)", err)
        self.assertNotIn("typed in", err)
        vibrate.assert_called_once()

    def test_no_type_skips_rish_without_warning(self):
        rc, out, err, vibrate = _run_otp("--no-type", available=False)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), CODE)
        self.assertNotIn("rish not found", err)
        self.assertNotIn("skipped typing", err)
        self.assertNotIn("typed in", err)
        vibrate.assert_called_once()

    def test_no_vibrate_does_not_vibrate(self):
        rc, out, err, vibrate = _run_otp("--no-type", "--no-vibrate", available=False)
        self.assertEqual(rc, 0)
        vibrate.assert_not_called()
        self.assertNotIn("rish not found", err)

    def test_rish_failure_warns_and_exits_zero(self):
        rc, out, err, vibrate = _run_otp(available=True, rish_cls=BoomRish)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), CODE)
        self.assertIn("rish failed; skipped typing (use --no-type to silence)", err)
        self.assertNotIn("typed in", err)
        vibrate.assert_called_once()

    def test_successful_type_reports_typed_in(self):
        rc, out, err, vibrate = _run_otp(available=True, rish_cls=FakeRish)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), CODE)
        self.assertIn("typed in", err)
        self.assertNotIn("skipped typing", err)
        vibrate.assert_called_once()

    def test_quiet_prints_only_the_code_but_keeps_rish_warning(self):
        rc, out, err, vibrate = _run_otp("--quiet", available=False)
        self.assertEqual(rc, 0)
        self.assertEqual(out, CODE + "\n")
        self.assertIn("rish not found; skipped typing (use --no-type to silence)", err)
        self.assertNotIn("Waiting up to", err)
        self.assertNotIn("typed in", err)
        self.assertNotIn("total ", err)
        vibrate.assert_called_once()

    def test_try_type_digits_returns_none_when_missing(self):
        err = io.StringIO()
        with patch("termux_grok.shizuku.available", return_value=False), redirect_stderr(err):
            self.assertIsNone(_try_type_digits(CODE))
        self.assertIn("rish not found; skipped typing (use --no-type to silence)", err.getvalue())

    def test_try_type_digits_returns_elapsed_on_success(self):
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.Rish", FakeRish):
            elapsed = _try_type_digits(CODE)
        self.assertIsNotNone(elapsed)
        self.assertGreaterEqual(elapsed, 0)


    def test_default_output_has_no_at(self):
        rc, out, err, vibrate = _run_otp(available=False)
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip(), CODE)
        self.assertNotIn("(from ", err)
        self.assertNotIn("@", out)
        self.assertNotIn("@", err)

    def test_show_source_prints_name_domain_and_subject_not_account(self):
        rc, out, err, vibrate = _run_otp("--show-source", available=False)
        self.assertEqual(rc, 0)
        self.assertIn("(from Pokemon Center (pokemon.co.jp): Your code)", err)
        self.assertNotIn("user@example.com", err)
        self.assertNotIn("alerts@pokemon.co.jp", err)

    def test_show_source_masks_bare_address(self):
        args = parse("--show-source")
        stdout, stderr = io.StringIO(), io.StringIO()
        res = _result()
        res["from_header"] = "alerts@pokemon.co.jp"
        from unittest.mock import patch
        from contextlib import redirect_stderr, redirect_stdout
        from types import SimpleNamespace
        with patch("termux_grok.mail.load_accounts", return_value=[SimpleNamespace(user="user@example.com")]), \
             patch("termux_grok.otp.wait_for_code", return_value=res), \
             patch("termux_grok.otp.vibrate"), \
             patch("termux_grok.shizuku.available", return_value=False):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                rc = cmd_otp(args)
        self.assertEqual(rc, 0)
        err = stderr.getvalue()
        self.assertIn("a***@pokemon.co.jp", err)
        self.assertNotIn("alerts@pokemon.co.jp", err)
        self.assertNotIn("user@example.com", err)

    def test_prestarted_shell_is_used(self):
        pre = FakeRish()
        err = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err):
            elapsed = _try_type_digits(CODE, shell=pre)
        self.assertIsNotNone(elapsed)
        self.assertEqual(pre.typed, [CODE])
        self.assertNotIn("skipped typing", err.getvalue())


if __name__ == "__main__":
    unittest.main()
