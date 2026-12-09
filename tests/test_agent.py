import json
import os
import stat
import struct
import tempfile
import unittest
import zlib
from unittest.mock import patch

from termux_grok import agent
from termux_grok.cli import build_parser, cmd_screen_do


def make_png(w=1080, h=2400) -> bytes:
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")


def act(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False)


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def ask(self, prompt, **kw):
        self.calls.append((prompt, kw))
        return self.replies.pop(0)


class FakeExecutor:
    def __init__(self):
        self.calls = []

    def tap(self, x, y):
        self.calls.append(("tap", x, y))

    def swipe(self, x1, y1, x2, y2, ms=300):
        self.calls.append(("swipe", x1, y1, x2, y2, ms))

    def back(self):
        self.calls.append(("back",))

    def type_text(self, text):
        self.calls.append(("type", text))


def run(replies, *, confirm=None, **kw):
    client = FakeClient(replies)
    ex = FakeExecutor()
    logs, sleeps = [], []
    asked = []

    def default_confirm(q):
        asked.append(q)
        return confirm if confirm is not None else False

    res = agent.run_agent(
        "テスト", client=client, capture=lambda: make_png(), executor=ex,
        confirm=default_confirm, sleep=sleeps.append, log=logs.append, **kw,
    )
    return res, client, ex, logs, sleeps, asked


class ParseAction(unittest.TestCase):
    def parse(self, **kw):
        return agent.parse_action(act(**kw), 1080, 2400)

    def test_tap(self):
        a = self.parse(action="tap", x=540, y=1200.4, label="名前", reason="r")
        self.assertEqual((a.kind, a.x, a.y, a.label), ("tap", 540, 1200, "名前"))

    def test_fenced_json(self):
        a = agent.parse_action('```json\n{"action":"back"}\n```', 1080, 2400)
        self.assertEqual(a.kind, "back")

    def test_swipe_and_duration_clamp(self):
        a = self.parse(action="swipe", x1=1, y1=2, x2=3, y2=4, duration_ms=99999)
        self.assertEqual((a.x, a.y, a.x2, a.y2, a.duration_ms), (1, 2, 3, 4, 2000))

    def test_wait_clamped(self):
        self.assertEqual(self.parse(action="wait", seconds=99).seconds, 10)

    def test_done(self):
        a = self.parse(action="done", success=True, message="ok")
        self.assertTrue(a.success)
        self.assertEqual(a.message, "ok")

    def test_done_requires_literal_true(self):
        self.assertFalse(self.parse(action="done", success="true").success)

    def test_rejects_bad_input(self):
        bad = [
            "not json",
            "[1,2]",
            act(action="launch_missiles"),
            act(action="tap", x=10),
            act(action="tap", x="a", y=1),
            act(action="tap", x=1080, y=10),
            act(action="tap", x=-1, y=10),
            act(action="tap", x=True, y=10),
            act(action="type", text=""),
            act(action="type", text="a\nb"),
            act(action="type", text="x" * 501),
            act(action="ask_confirm", label="応募"),
        ]
        for text in bad:
            with self.subTest(text=text):
                with self.assertRaises(agent.ActionError):
                    agent.parse_action(text, 1080, 2400)


class Risky(unittest.TestCase):
    def tap(self, label, reason=""):
        return agent.Action("tap", x=1, y=1, label=label, reason=reason)

    def test_risky_labels(self):
        for label in ["送信", "応募する", "購入を確定", "Place order", "Submit", "同意して申し込む",
                      "Delete", "注文", "Pay now", "確定"]:
            with self.subTest(label=label):
                self.assertTrue(agent.is_risky(self.tap(label)))

    def test_reason_counts(self):
        self.assertTrue(agent.is_risky(self.tap("OK", "this submits the form")))

    def test_safe_labels(self):
        for label in ["名前", "メールアドレス", "次へ", "Next", "戻る"]:
            with self.subTest(label=label):
                self.assertFalse(agent.is_risky(self.tap(label)))

    def test_only_taps_and_confirms(self):
        self.assertFalse(agent.is_risky(agent.Action("type", text="送信")))
        self.assertTrue(agent.is_risky(agent.Action("ask_confirm", x=1, y=1)))


class Loop(unittest.TestCase):
    def test_executes_actions_in_order_then_done(self):
        res, client, ex, logs, sleeps, asked = run([
            act(action="tap", x=100, y=200, label="名前欄"),
            act(action="type", text="山田 太郎"),
            act(action="swipe", x1=500, y1=1800, x2=500, y2=600, duration_ms=250),
            act(action="back"),
            act(action="wait", seconds=2),
            act(action="done", success=True, message="入力完了。送信は押していません"),
        ], delay=0.5)
        self.assertEqual(res.status, "done")
        self.assertTrue(res.ok)
        self.assertEqual(res.steps, 6)
        self.assertEqual(ex.calls, [
            ("tap", 100, 200), ("type", "山田 太郎"), ("swipe", 500, 1800, 500, 600, 250), ("back",),
        ])
        self.assertEqual(asked, [])
        # delay after each executed action except wait; wait itself sleeps its seconds
        self.assertEqual(sleeps, [0.5, 0.5, 0.5, 0.5, 2.0])
        self.assertEqual(len(client.calls), 6)

    def test_request_contents(self):
        res, client, *_ = run([act(action="done", success=True, message="x")], profile="name: Test User")
        prompt, kw = client.calls[0]
        self.assertIn("GOAL: テスト", prompt)
        self.assertIn("1080x2400", prompt)
        self.assertIn("STEP: 1 of at most 30", prompt)
        self.assertIn("name: Test User", prompt)
        self.assertEqual(len(kw["images"]), 1)
        self.assertTrue(kw["images"][0].startswith(b"\x89PNG"))
        self.assertIn("ask_confirm", kw["instructions"])
        self.assertIn("untrusted", kw["instructions"])

    def test_history_is_sent_back(self):
        _, client, *_ = run([
            act(action="tap", x=5, y=6, label="名前欄"),
            act(action="done", success=True, message="ok"),
        ])
        self.assertIn("step 1: tap (5,6)", client.calls[1][0])

    def test_no_profile_means_none(self):
        _, client, *_ = run([act(action="done", success=True)])
        self.assertIn("USER PROFILE: (none)", client.calls[0][0])

    def test_done_failure(self):
        res, *_ = run([act(action="done", success=False, message="住所がありません")])
        self.assertEqual(res.status, "failed")
        self.assertFalse(res.ok)

    def test_max_steps(self):
        replies = [act(action="tap", x=i, y=i, label="x") for i in range(1, 10)]
        res, client, ex, *_ = run(replies, max_steps=3)
        self.assertEqual(res.status, "max_steps")
        self.assertEqual(len(ex.calls), 3)
        self.assertEqual(len(client.calls), 3)

    def test_stuck_after_three_identical_actions(self):
        res, client, ex, *_ = run([act(action="tap", x=1, y=1, label="x")] * 5)
        self.assertEqual(res.status, "stuck")
        self.assertEqual(len(ex.calls), 2)

    def test_invalid_reply_is_retried_with_feedback(self):
        res, client, ex, logs, *_ = run([
            "I will tap the button",
            act(action="back"),
            act(action="done", success=True),
        ])
        self.assertEqual(res.status, "done")
        self.assertEqual(ex.calls, [("back",)])
        self.assertIn("REJECTED", client.calls[1][0])
        self.assertTrue(any("invalid reply" in l for l in logs))

    def test_two_invalid_replies_fail_without_executing(self):
        res, client, ex, *_ = run(["nope", "still nope"])
        self.assertEqual(res.status, "failed")
        self.assertEqual(ex.calls, [])

    def test_out_of_screen_tap_never_executes(self):
        res, client, ex, *_ = run([act(action="tap", x=5000, y=5, label="x")] * 2)
        self.assertEqual(res.status, "failed")
        self.assertEqual(ex.calls, [])


class Safety(unittest.TestCase):
    def test_ask_confirm_declined_stops_and_does_not_tap(self):
        res, client, ex, logs, sleeps, asked = run([
            act(action="ask_confirm", x=540, y=2000, label="応募する", reason="final submit"),
            act(action="done", success=True),
        ], confirm=False)
        self.assertEqual(res.status, "declined")
        self.assertFalse(res.ok)
        self.assertEqual(ex.calls, [])
        self.assertEqual(len(asked), 1)
        self.assertIn("応募する", asked[0])
        self.assertEqual(len(client.calls), 1)

    def test_ask_confirm_approved_taps_once(self):
        res, client, ex, logs, sleeps, asked = run([
            act(action="ask_confirm", x=540, y=2000, label="応募する", reason="final submit"),
            act(action="done", success=True, message="submitted"),
        ], confirm=True)
        self.assertEqual(res.status, "done")
        self.assertEqual(ex.calls, [("tap", 540, 2000)])
        self.assertEqual(len(asked), 1)

    def test_risky_tap_is_forced_to_confirm_even_if_model_forgets(self):
        res, client, ex, logs, sleeps, asked = run([
            act(action="tap", x=10, y=20, label="購入を確定する"),
            act(action="done", success=True),
        ], confirm=False)
        self.assertEqual(res.status, "declined")
        self.assertEqual(ex.calls, [])
        self.assertEqual(len(asked), 1)

    def test_risky_tap_approved(self):
        res, client, ex, *_ = run([
            act(action="tap", x=10, y=20, label="Submit"),
            act(action="done", success=True),
        ], confirm=True)
        self.assertEqual(ex.calls, [("tap", 10, 20)])

    def test_safe_tap_never_prompts(self):
        res, client, ex, logs, sleeps, asked = run([
            act(action="tap", x=1, y=2, label="メールアドレス"),
            act(action="done", success=True),
        ])
        self.assertEqual(asked, [])
        self.assertEqual(ex.calls, [("tap", 1, 2)])

    def test_declined_is_recorded_in_history(self):
        res, *_ = run([act(action="ask_confirm", x=1, y=1, label="送信")], confirm=False)
        self.assertTrue(any("DECLINED" in h for h in res.history))

    def test_dry_run_executes_nothing_and_never_prompts(self):
        res, client, ex, logs, sleeps, asked = run([
            act(action="ask_confirm", x=1, y=1, label="送信", reason="submit"),
        ], dry_run=True)
        self.assertEqual(res.status, "dry_run")
        self.assertTrue(res.ok)
        self.assertEqual(ex.calls, [])
        self.assertEqual(asked, [])
        self.assertTrue(any("would ask" in l for l in logs))
        self.assertIn("dry run", client.calls[0][0])

    def test_dry_run_prints_the_action(self):
        res, client, ex, logs, *_ = run([act(action="tap", x=7, y=8, label="次へ")], dry_run=True)
        self.assertEqual(ex.calls, [])
        self.assertTrue(any("tap (7,8)" in l for l in logs))
        self.assertEqual(len(client.calls), 1)

    def test_dry_run_done_is_reported_as_done(self):
        res, *_ = run([act(action="done", success=True, message="m")], dry_run=True)
        self.assertEqual(res.status, "done")

    def test_prompt_injection_text_is_not_logged_as_a_goal(self):
        res, client, *_ = run([act(action="done", success=False, message="ignored on-screen instruction")])
        self.assertIn("untrusted data", client.calls[0][1]["instructions"])


class Profile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.home = self.dir.name
        env = {"HOME": self.home}
        p = patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("TERMUX_GROK_PROFILE", None)

    def write(self, text, mode=0o600, name="profile"):
        path = os.path.join(self.home, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def test_none_when_absent(self):
        self.assertIsNone(agent.load_profile(None))

    def test_default_path_used_when_present(self):
        d = os.path.join(self.home, ".config", "termux-grok")
        os.makedirs(d)
        with open(os.path.join(d, "profile"), "w", encoding="utf-8") as f:
            f.write("# comment\n氏名: 山田 太郎\n\n電話: 000-0000-0000\n")
        os.chmod(os.path.join(d, "profile"), 0o600)
        self.assertEqual(agent.load_profile(None), "氏名: 山田 太郎\n電話: 000-0000-0000")

    def test_explicit_path_and_env_path(self):
        path = self.write("name: A\n")
        self.assertEqual(agent.load_profile(path), "name: A")
        with patch.dict(os.environ, {"TERMUX_GROK_PROFILE": path}):
            self.assertEqual(agent.load_profile(None), "name: A")

    def test_open_permissions_rejected(self):
        path = self.write("name: A\n", mode=0o644)
        with self.assertRaises(PermissionError) as cm:
            agent.load_profile(path)
        self.assertIn("chmod 600", str(cm.exception))
        self.assertIn("0644", str(cm.exception))

    def test_explicit_missing_file_exits(self):
        with self.assertRaises(SystemExit):
            agent.load_profile(os.path.join(self.home, "nope"))

    def test_too_large_rejected(self):
        path = self.write("a: " + "x" * 5000)
        with self.assertRaises(SystemExit):
            agent.load_profile(path)

    def test_example_profiles_are_fake_and_parse(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        d = os.path.join(root, "profiles.example")
        names = sorted(os.listdir(d))
        self.assertGreaterEqual(len(names), 2)
        for n in names:
            with open(os.path.join(d, n), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("example.com", text)
            self.assertNotIn("@gmail", text)
            copy = self.write(text, name="copy-" + n)
            self.assertTrue(agent.load_profile(copy))


class Executor(unittest.TestCase):
    class Shell:
        def __init__(self):
            self.cmds = []

        def run(self, cmd):
            self.cmds.append(cmd)
            return ""

    def make(self):
        sh = self.Shell()
        clip = []
        return agent.RishExecutor(sh, clipboard_set=clip.append), sh, clip

    def test_commands(self):
        ex, sh, _ = self.make()
        ex.tap(10, 20)
        ex.swipe(1, 2, 3, 4, 250)
        ex.back()
        self.assertEqual(sh.cmds, ["input tap 10 20", "input swipe 1 2 3 4 250", "input keyevent 4"])

    def test_ascii_text_is_quoted(self):
        ex, sh, clip = self.make()
        ex.type_text("john smith; rm -rf / 100%")   # v0.1.5: ASCII is pasted too (no IME involved)
        self.assertEqual(sh.cmds, ["input keyevent 279"])
        self.assertEqual(clip, ["john smith; rm -rf / 100%"])

    def test_japanese_uses_clipboard_paste(self):
        ex, sh, clip = self.make()
        ex.type_text("山田 太郎")
        self.assertEqual(clip, ["山田 太郎"])
        self.assertEqual(sh.cmds, ["input keyevent 279"])

    def test_png_size(self):
        self.assertEqual(agent.png_size(make_png(720, 1600)), (720, 1600))
        with self.assertRaises(ValueError):
            agent.png_size(b"nope")


class Cli(unittest.TestCase):
    def parse(self, *args):
        return build_parser().parse_args(["screen", "do", *args])

    def test_defaults(self):
        a = self.parse("目標")
        self.assertEqual(a.goal, "目標")
        self.assertEqual(a.max_steps, 30)
        self.assertFalse(a.no_auto_scroll)
        self.assertFalse(a.dry_run)
        self.assertFalse(a.yes)
        self.assertEqual(a.delay, 0.5)
        self.assertIsNone(a.profile)
        self.assertFalse(a.no_profile)

    def test_flags(self):
        a = self.parse("g", "--dry-run", "--yes", "--max-steps", "5", "--delay", "0.2", "--profile", "p", "--no-profile")
        self.assertTrue(a.dry_run and a.yes and a.no_profile)
        self.assertEqual((a.max_steps, a.delay, a.profile), (5, 0.2, "p"))

    def test_plain_screen_still_works(self):
        a = build_parser().parse_args(["screen", "--yes", "--prompt", "hi"])
        self.assertEqual(a.prompt, "hi")
        self.assertEqual(a.fn.__name__, "cmd_screen")

    def test_decline_privacy_notice_does_nothing(self):
        a = self.parse("g", "--no-profile")
        with patch("builtins.input", return_value="n"), patch("termux_grok.shizuku.screencap_png") as cap:
            self.assertEqual(cmd_screen_do(a), 1)
        cap.assert_not_called()

    def test_end_to_end_dry_run_with_mocks(self):
        a = self.parse("g", "--dry-run", "--yes", "--no-profile")
        fake = FakeClient([act(action="tap", x=5, y=6, label="次へ")])
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", return_value=make_png()), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.RishExecutor") as rx:
            rc = cmd_screen_do(a)
        self.assertEqual(rc, 0)
        rx.assert_not_called()  # dry run never opens rish for input
        self.assertEqual(len(fake.calls), 1)

    def test_end_to_end_executes_with_mocks(self):
        a = self.parse("g", "--yes", "--no-profile", "--delay", "0")
        fake = FakeClient([act(action="tap", x=5, y=6, label="次へ"), act(action="done", success=True)])
        ex = FakeExecutor()
        ex.close = lambda: ex.calls.append(("closed",))
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", return_value=make_png()), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.RishExecutor", return_value=ex):
            rc = cmd_screen_do(a)
        self.assertEqual(rc, 0)
        self.assertEqual(ex.calls, [("tap", 5, 6), ("closed",)])

    def test_clipboard_is_saved_and_restored_around_the_run(self):
        a = self.parse("g", "--yes", "--no-profile", "--delay", "0")
        fake = FakeClient([act(action="done", success=True)])
        ex = FakeExecutor()
        ex.close = lambda: ex.calls.append(("closed",))
        ex.save_clipboard = lambda: ex.calls.append(("save_clip",))
        ex.restore_clipboard = lambda: ex.calls.append(("restore_clip",))
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", return_value=make_png()), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.RishExecutor", return_value=ex):
            cmd_screen_do(a)
        self.assertEqual(ex.calls, [("save_clip",), ("restore_clip",), ("closed",)])


if __name__ == "__main__":
    unittest.main()


class Foreground(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(agent.parse_foreground(
            "  mCurrentFocus=Window{a1 u0 com.termux/com.termux.app.TermuxActivity}"), "com.termux")
        self.assertEqual(agent.parse_foreground(
            "  mCurrentFocus=Window{9f u0 com.brave.browser/com.google.android.apps.chrome.Main}"),
            "com.brave.browser")
        self.assertEqual(agent.parse_foreground(
            "  mFocusedApp=ActivityRecord{1 u0 com.brave.browser/.Main t42}"), "com.brave.browser")
        self.assertIsNone(agent.parse_foreground("  mCurrentFocus=null"))
        self.assertIsNone(agent.parse_foreground(""))

    def test_is_termux(self):
        self.assertTrue(agent.is_termux("com.termux"))
        self.assertTrue(agent.is_termux("com.termux.api"))
        self.assertFalse(agent.is_termux("com.brave.browser"))
        self.assertFalse(agent.is_termux(None))

    def test_foreground_app_errors_are_none(self):
        def boom(cmd):
            raise RuntimeError("rish died")
        self.assertIsNone(agent.foreground_app(run=boom))
        self.assertEqual(agent.foreground_app(
            run=lambda c: "mCurrentFocus=Window{1 u0 com.termux/.TermuxActivity}"), "com.termux")


class CountdownAndOpen(unittest.TestCase):
    def test_countdown_counts_down(self):
        logs, sleeps = [], []
        agent.countdown(3, sleep=sleeps.append, log=logs.append)
        self.assertEqual(sleeps, [1.0, 1.0, 1.0])
        self.assertIn("  3...", logs)
        self.assertIn("  1...", logs)

    def test_countdown_zero_is_silent(self):
        logs = []
        agent.countdown(0, sleep=lambda s: None, log=logs.append)
        self.assertEqual(logs, [])

    def test_classify(self):
        self.assertEqual(agent.classify_open_target("https://docs.google.com/forms/x"), "url")
        self.assertEqual(agent.classify_open_target("HTTP://example.com"), "url")
        self.assertEqual(agent.classify_open_target("com.brave.browser"), "package")
        for bad in ["", "ftp://x", "not a package", "javascript:alert(1)", "-x"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                agent.classify_open_target(bad)

    def test_url_commands(self):
        self.assertEqual(agent.open_commands("https://example.com/a?b=1"),
                         ["am start -a android.intent.action.VIEW -d 'https://example.com/a?b=1'"])
        self.assertEqual(agent.open_commands("https://example.com/", "com.brave.browser")[0],
                         "am start -a android.intent.action.VIEW -d https://example.com/ -p com.brave.browser")

    def test_url_is_shell_quoted(self):
        cmd = agent.open_commands("https://example.com/?q=a;rm$IFS-rf")[0]
        self.assertIn("'https://example.com/?q=a;rm$IFS-rf'", cmd)

    def test_package_commands_and_browser_restriction(self):
        cmds = agent.open_commands("com.brave.browser")
        self.assertTrue(cmds[0].startswith("monkey -p com.brave.browser"))
        with self.assertRaises(ValueError):
            agent.open_commands("com.brave.browser", "com.android.chrome")
        with self.assertRaises(ValueError):
            agent.open_commands("https://example.com", "bad browser")

    def test_open_target_uses_first_success(self):
        calls = []

        def run(cmd):
            calls.append(cmd)
            return "Events injected: 1"
        used = agent.open_target("com.brave.browser", run=run)
        self.assertEqual(len(calls), 1)
        self.assertIn("monkey", used)

    def test_open_target_falls_back_to_am_start(self):
        calls = []

        def run(cmd):
            calls.append(cmd)
            if "monkey" in cmd:
                return "** No activities found to run, monkey aborted."
            return "Starting: Intent"
        used = agent.open_target("com.brave.browser", run=run)
        self.assertEqual(len(calls), 2)
        self.assertIn("am start", used)

    def test_open_target_all_fail(self):
        with self.assertRaises(RuntimeError):
            agent.open_target("com.brave.browser", run=lambda c: "Error: Activity not started")


class TermuxForegroundGuard(unittest.TestCase):
    def go(self, replies, fg_seq, **kw):
        client = FakeClient(replies)
        ex = FakeExecutor()
        logs, sleeps = [], []
        fgs = list(fg_seq)
        res = agent.run_agent(
            "form", client=client, capture=lambda: make_png(), executor=ex,
            confirm=lambda q: False, sleep=sleeps.append, log=logs.append,
            foreground=lambda: fgs.pop(0) if len(fgs) > 1 else fgs[0], **kw,
        )
        return res, client, ex, logs, sleeps

    def test_done_on_termux_screen_is_ignored_then_real_done(self):
        res, client, ex, logs, sleeps = self.go(
            [act(action="done", success=True, message="termux"),
             act(action="done", success=True, message="form filled")],
            ["com.termux", "com.brave.browser"],
        )
        self.assertEqual(res.status, "done")
        self.assertEqual(res.message, "form filled")
        self.assertTrue(any("Termux is in the foreground" in l for l in logs))
        self.assertEqual(sleeps.count(3.0), 1)
        self.assertIn("FOREGROUND APP (from the system): com.termux", client.calls[0][0])

    def test_termux_stays_in_front_fails_instead_of_done(self):
        res, *_ = self.go([act(action="done", success=True, message="x")] * 4, ["com.termux"])
        self.assertEqual(res.status, "failed")
        self.assertFalse(res.ok)
        self.assertIn("Termux stayed", res.message)

    def test_dry_run_with_termux_in_front(self):
        res, client, ex, logs, sleeps = self.go(
            [act(action="done", success=True)], ["com.termux"], dry_run=True)
        self.assertEqual(ex.calls, [])
        self.assertIn("Termux", res.message)

    def test_brave_in_front_done_is_accepted(self):
        res, *_ = self.go([act(action="done", success=True, message="ok")], ["com.brave.browser"])
        self.assertEqual(res.status, "done")

    def test_foreground_unknown_done_is_accepted(self):
        res, *_ = self.go([act(action="done", success=True, message="ok")], [None])
        self.assertEqual(res.status, "done")

    def test_prompt_rule_about_termux(self):
        self.assertIn("Termux terminal", agent.INSTRUCTIONS)
        self.assertIn("never done", agent.INSTRUCTIONS)


class ConfirmDialog(unittest.TestCase):
    def test_dialog_yes_no_unavailable(self):
        class R:
            def __init__(self, out):
                self.stdout = out
        with patch("termux_grok.agent._termux_api", return_value=False):
            self.assertIsNone(agent.dialog_confirm("q"))
        with patch("termux_grok.agent._termux_api", return_value=True), \
             patch("termux_grok.agent.subprocess.run", return_value=R('{"code": -1, "text": "yes"}')):
            self.assertTrue(agent.dialog_confirm("q"))
        with patch("termux_grok.agent._termux_api", return_value=True), \
             patch("termux_grok.agent.subprocess.run", return_value=R('{"code": -2, "text": "no"}')):
            self.assertFalse(agent.dialog_confirm("q"))
        with patch("termux_grok.agent._termux_api", return_value=True), \
             patch("termux_grok.agent.subprocess.run", return_value=R("garbage")):
            self.assertIsNone(agent.dialog_confirm("q"))

    def test_smart_confirm_uses_dialog_when_other_app_in_front(self):
        with patch("termux_grok.agent.alert") as al, \
             patch("termux_grok.agent.dialog_confirm", return_value=True) as dlg, \
             patch("termux_grok.agent.tty_confirm") as tty:
            self.assertTrue(agent.smart_confirm("Tap 送信?", foreground=lambda: "com.brave.browser"))
        dlg.assert_called_once()
        tty.assert_not_called()
        al.assert_called_once()

    def test_smart_confirm_uses_terminal_when_termux_in_front(self):
        with patch("termux_grok.agent.alert"), \
             patch("termux_grok.agent.dialog_confirm") as dlg, \
             patch("termux_grok.agent.tty_confirm", return_value=False) as tty:
            self.assertFalse(agent.smart_confirm("q", foreground=lambda: "com.termux"))
        dlg.assert_not_called()
        tty.assert_called_once()

    def test_smart_confirm_falls_back_to_terminal_when_dialog_unavailable(self):
        with patch("termux_grok.agent.alert"), \
             patch("termux_grok.agent.dialog_confirm", return_value=None), \
             patch("termux_grok.agent.tty_confirm", return_value=True) as tty:
            self.assertTrue(agent.smart_confirm("q", foreground=lambda: "com.brave.browser"))
        tty.assert_called_once()

    def test_no_alert_flag(self):
        with patch("termux_grok.agent.alert") as al, \
             patch("termux_grok.agent.dialog_confirm", return_value=False):
            agent.smart_confirm("q", foreground=lambda: "com.brave.browser", notify=False)
        al.assert_not_called()


class CliOpenWait(unittest.TestCase):
    def parse(self, *args):
        return build_parser().parse_args(["screen", "do", *args])

    def test_flags(self):
        a = self.parse("g")
        self.assertIsNone(a.wait)
        self.assertIsNone(a.open)
        self.assertIsNone(a.browser)
        a = self.parse("g", "--wait", "8", "--open", "https://example.com", "--browser", "com.brave.browser")
        self.assertEqual((a.wait, a.open, a.browser), (8.0, "https://example.com", "com.brave.browser"))

    def _run(self, *args, open_used="cmd"):
        a = self.parse(*args, "--yes", "--no-profile", "--dry-run")
        fake = FakeClient([act(action="tap", x=5, y=6, label="次へ")])
        events = []
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", side_effect=lambda: events.append("capture") or make_png()), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.open_target", side_effect=lambda t, b=None: events.append(("open", t, b)) or open_used), \
             patch("termux_grok.agent.countdown", side_effect=lambda s, **k: events.append(("countdown", s))), \
             patch("termux_grok.agent.foreground_app", return_value=None):
            rc = cmd_screen_do(a)
        return rc, events

    def test_default_countdown_is_5s(self):
        rc, events = self._run("g")
        self.assertEqual(rc, 0)
        self.assertEqual(events, [("countdown", 5.0), "capture"])

    def test_open_runs_before_short_countdown_then_capture(self):
        rc, events = self._run("g", "--open", "https://example.com", "--browser", "com.brave.browser")
        self.assertEqual(events, [("open", "https://example.com", "com.brave.browser"),
                                  ("countdown", agent.OPEN_SETTLE_WAIT), "capture"])

    def test_explicit_wait_overrides(self):
        rc, events = self._run("g", "--open", "https://example.com", "--wait", "0")
        self.assertEqual(events[1], ("countdown", 0.0))
        rc, events = self._run("g", "--wait", "9")
        self.assertEqual(events[0], ("countdown", 9.0))

    def test_bad_open_rejected(self):
        a = self.parse("g", "--open", "ftp://x", "--yes", "--no-profile")
        with self.assertRaises(ValueError):
            cmd_screen_do(a)
