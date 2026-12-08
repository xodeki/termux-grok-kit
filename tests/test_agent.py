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
        self.assertIn("STEP: 1 of at most 15", prompt)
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

    def test_example_file_is_fake_and_parses(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ex = os.path.join(root, "profile.example")
        self.assertTrue(os.path.isfile(ex))
        with open(ex, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("@gmail", text)
        self.assertIn("example", text)
        os.chmod(self.write(text, name="copy"), 0o600)
        self.assertTrue(agent.load_profile(os.path.join(self.home, "copy")))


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
        ex.type_text("john smith; rm -rf / 100%")
        self.assertEqual(sh.cmds, ["input text 'john%ssmith;%srm%s-rf%s/%s100%%'"])
        self.assertEqual(clip, [])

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
        self.assertEqual(a.max_steps, 15)
        self.assertFalse(a.dry_run)
        self.assertFalse(a.yes)
        self.assertEqual(a.delay, 1.0)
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


if __name__ == "__main__":
    unittest.main()
