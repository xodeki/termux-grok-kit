"""otp latency: return as soon as the code is found, use EXISTS pushes, stage timings."""
from __future__ import annotations

import os
import threading
import time
import unittest

os.environ["TZ"] = "Asia/Tokyo"
time.tzset()

from termux_grok import mail, otp
from termux_grok.otp import format_timing_report

try:
    from tests.test_mail_imap import MockIMAPServer, _connect
except ImportError:  # run from inside tests/
    from test_mail_imap import MockIMAPServer, _connect


class LatencyBase(unittest.TestCase):
    def serve(self, **kw) -> MockIMAPServer:
        srv = MockIMAPServer()
        for k, v in kw.items():
            setattr(srv, k, v)
        srv.start()
        self.addCleanup(srv.close)
        time.sleep(0.05)
        return srv

    def watch(self, srv, mode="hybrid", poll_method="noop", timeout=5.0, poll=0.15,
              accounts=1, add_after=0.2):
        def opener(acct, mailbox):
            m = _connect(srv.port)
            setattr(m, "_mailbox", mailbox)
            mail.remember_exists(m)
            return m

        delivered = {}

        def add_soon():
            time.sleep(add_after)
            delivered["t"] = time.time()
            srv.silent_add()

        if add_after is not None:
            threading.Thread(target=add_soon, daemon=True).start()
        t0 = time.time()
        res = otp.wait_for_code(
            [mail.Account(f"user{i}", "pass", "127.0.0.1") for i in range(accounts)],
            timeout=timeout, poll=poll, mode=mode, poll_method=poll_method, opener=opener,
        )
        return res, time.time() - t0, delivered.get("t")


class ReturnWithoutWaitingForShutdown(LatencyBase):
    def test_returns_promptly_when_logout_is_slow(self):
        # Detection via poll; the IDLE watchers then leave IDLE and log out slowly.
        srv = self.serve(logout_delay=1.5)
        res, _, t_delivered = self.watch(srv, accounts=4)
        returned = time.time()
        self.assertIsNotNone(res)
        self.assertEqual(res["code"], "123456")
        self.assertLess(
            returned - res["received_at"], 0.5,
            "wait_for_code must return as soon as the code is stored, not after LOGOUT",
        )

    def test_previous_run_watchers_do_not_stop_next_run(self):
        srv = self.serve(logout_delay=1.0)
        res, _, _ = self.watch(srv)
        self.assertIsNotNone(res)
        # Start a second wait right away while the first run's watchers are still closing.
        srv2 = self.serve()
        res2, _, _ = self.watch(srv2, timeout=3.0)
        self.assertIsNotNone(res2, "a new run must not be stopped by the previous run")
        self.assertEqual(res2["code"], "123456")

    def test_timeout_still_returns_none(self):
        srv = self.serve()
        res, elapsed, _ = self.watch(srv, timeout=0.6, add_after=None)
        self.assertIsNone(res)
        self.assertGreaterEqual(elapsed, 0.5)
        self.assertLess(elapsed, 4.0)


class ExistsSignals(LatencyBase):
    def test_noop_exists_detects_when_status_never_updates(self):
        srv = self.serve(status_always_stale=True, noop_reports_exists=True)
        res, elapsed, t_delivered = self.watch(srv, timeout=3.0)
        self.assertIsNotNone(res, "NOOP EXISTS should reveal the new message")
        self.assertEqual(res.get("detected_via"), "poll")
        self.assertLess(res["received_at"] - t_delivered, 1.5)

    def test_idle_push_detects_when_status_never_updates(self):
        srv = self.serve(status_always_stale=True, noop_reports_exists=False,
                         push_on_silent_add=True)
        res, elapsed, t_delivered = self.watch(srv, timeout=3.0)
        self.assertIsNotNone(res, "IDLE EXISTS should reveal the new message")
        self.assertEqual(res.get("detected_via"), "idle")
        self.assertLess(res["received_at"] - t_delivered, 1.5)

    def test_idle_mode_push_detects_when_status_never_updates(self):
        srv = self.serve(status_always_stale=True, push_on_silent_add=True)
        res, elapsed, t_delivered = self.watch(srv, mode="idle", timeout=3.0)
        self.assertIsNotNone(res)
        self.assertEqual(res.get("detected_via"), "idle")

    def test_unreadable_message_is_retried_not_skipped(self):
        srv = self.serve(status_always_stale=True, noop_reports_exists=True, fetch_hidden=True)

        def reveal():
            time.sleep(1.2)
            srv.fetch_hidden = False

        threading.Thread(target=reveal, daemon=True).start()
        res, elapsed, t_delivered = self.watch(srv, mode="poll", timeout=4.0)
        self.assertIsNotNone(res, "a message that could not be read at first must be retried")
        self.assertEqual(res["code"], "123456")


class StageTiming(LatencyBase):
    def test_result_records_noticed_at(self):
        srv = self.serve()
        res, _, t_delivered = self.watch(srv)
        self.assertIsNotNone(res)
        self.assertIn("noticed_at", res)
        self.assertLessEqual(res["noticed_at"], res["received_at"])
        self.assertGreaterEqual(res["noticed_at"], t_delivered - 0.01)

    def test_report_shows_fetch_stage(self):
        lines = format_timing_report(
            started_at=1000.0, received_at=1010.40, finished_at=1010.45,
            printed_s=0.01, noticed_at=1010.10,
        )
        self.assertIn("fetch+read 0.30s", "\n".join(lines))
        self.assertTrue(all("@" not in l for l in lines))

    def test_report_without_noticed_at_unchanged(self):
        lines = format_timing_report(
            started_at=1000.0, received_at=1010.40, finished_at=1010.45, printed_s=0.01,
        )
        self.assertFalse(any(l.startswith("stages:") for l in lines))


if __name__ == "__main__":
    unittest.main()
