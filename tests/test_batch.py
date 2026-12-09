import io
import json
import os
import shutil
import struct
import unittest
import zlib
from contextlib import redirect_stderr
from unittest.mock import patch

from termux_grok import agent, grok, imaging
from termux_grok.cli import build_parser, cmd_screen_do

from test_agent import FakeClient, FakeExecutor, act, make_png


def batch(*items):
    return json.dumps({"actions": list(items)}, ensure_ascii=False)


def fill(x, y, text, label="field", **kw):
    return {"action": "fill", "x": x, "y": y, "text": text, "label": label, **kw}


def real_png(w, h, rgb=(200, 220, 255)) -> bytes:
    """A real, decodable PNG (solid colour)."""
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    row = b"\x00" + bytes(rgb) * w
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * h)) + chunk(b"IEND", b""))


class Run:
    """Helper running run_agent against fakes."""

    def __init__(self, replies, **kw):
        self.client = FakeClient(replies)
        self.ex = FakeExecutor()
        self.logs, self.sleeps, self.asked = [], [], []
        confirm = kw.pop("confirm", False)

        def ask(q):
            self.asked.append(q)
            return confirm
        self.res = agent.run_agent(
            "goal", client=self.client, capture=lambda: make_png(), executor=self.ex,
            confirm=ask, sleep=self.sleeps.append, log=self.logs.append, **kw)


class ParseBatch(unittest.TestCase):
    def p(self, text, **kw):
        return agent.parse_actions(text, 1080, 2400, **kw)

    def test_actions_list_with_fill(self):
        acts = self.p(batch(fill(100, 200, "山田 太郎", "名前"), {"action": "tap", "x": 5, "y": 6}))
        self.assertEqual([a.kind for a in acts], ["fill", "tap"])
        self.assertEqual((acts[0].x, acts[0].y, acts[0].text, acts[0].label), (100, 200, "山田 太郎", "名前"))

    def test_type_key_spelling(self):
        acts = self.p(json.dumps({"actions": [{"type": "fill", "x": 1, "y": 2, "text": "a"}]}))
        self.assertEqual(acts[0].kind, "fill")

    def test_action_type_still_means_typing(self):
        acts = self.p(json.dumps({"actions": [{"action": "type", "text": "abc"}]}))
        self.assertEqual((acts[0].kind, acts[0].text), ("type", "abc"))

    def test_bare_list_and_single_object(self):
        self.assertEqual(len(self.p(json.dumps([{"action": "back"}, {"action": "back"}]))), 2)
        self.assertEqual(self.p(json.dumps({"action": "back"}))[0].kind, "back")

    def test_fenced(self):
        self.assertEqual(len(self.p("```json\n" + batch(fill(1, 2, "a")) + "\n```")), 1)

    def test_cap_truncates(self):
        acts = self.p(batch(*[fill(1, i, "a") for i in range(10)]), max_batch=3)
        self.assertEqual(len(acts), 3)

    def test_rejects(self):
        bad = [
            batch(),
            json.dumps({"actions": "x"}),
            batch(fill(1, 2, "")),
            batch(fill(1, 2, "a\nb")),
            batch(fill(5000, 2, "a")),
            batch({"action": "fill", "x": 1, "y": 2}),
            batch({"action": "nope"}),
            batch(fill(1, 2, "ok"), {"action": "launch"}),
            batch({"action": "done", "success": True}, fill(1, 2, "a")),
            batch("string"),
            "not json",
        ]
        for text in bad:
            with self.subTest(text=text[:50]), self.assertRaises(agent.ActionError):
                self.p(text)

    def test_done_last_is_fine(self):
        acts = self.p(batch(fill(1, 2, "a"), {"action": "done", "success": True, "message": "m"}))
        self.assertEqual(acts[-1].kind, "done")

    def test_single_parse_action_accepts_fill(self):
        self.assertEqual(agent.parse_action(json.dumps(fill(1, 2, "a")), 100, 100).kind, "fill")


class RiskyFill(unittest.TestCase):
    def test_fill_risk(self):
        f = lambda label: agent.Action("fill", x=1, y=1, text="a", label=label)
        self.assertTrue(agent.is_risky(f("送信")))
        self.assertTrue(agent.is_risky(f("Submit")))
        self.assertFalse(agent.is_risky(f("Confirm email")))
        self.assertFalse(agent.is_risky(f("メールアドレス")))
        self.assertFalse(agent.is_risky(f("お名前")))


class Batching(unittest.TestCase):
    def test_one_screenshot_fills_many_fields_in_one_api_call(self):
        r = Run([
            batch(fill(100, 300, "山田 太郎"), fill(100, 500, "ヤマダ タロウ"), fill(100, 700, "taro@example.com")),
            batch({"action": "done", "success": True, "message": "ok"}),
        ], delay=0.5, action_delay=0.2)
        self.assertEqual(r.res.status, "done")
        self.assertEqual(len(r.client.calls), 2)  # 1 batch + 1 verification
        self.assertEqual(r.ex.calls, [
            ("tap", 100, 300), ("type", "山田 太郎"),
            ("tap", 100, 500), ("type", "ヤマダ タロウ"),
            ("tap", 100, 700), ("type", "taro@example.com"),
        ])
        self.assertEqual(r.asked, [])
        # tap->type pause (fill) + pause between actions; one settle delay after the batch
        self.assertEqual(r.sleeps.count(0.5), 1)
        self.assertEqual(r.sleeps.count(0.2), 3 + 2)
        self.assertEqual(r.res.timings["actions"], 3)

    def test_previously_needed_many_steps_now_one(self):
        r = Run([batch(*[fill(100, 100 + 100 * i, f"v{i}") for i in range(4)]),
                 batch({"action": "done", "success": True})])
        self.assertEqual(r.res.steps, 2)

    def test_batch_cap(self):
        r = Run([batch(*[fill(100, 100 + 10 * i, "a") for i in range(6)]),
                 batch({"action": "done", "success": True})], max_batch=2, keyboard_limit=1.0)
        self.assertEqual(sum(1 for c in r.ex.calls if c[0] == "tap"), 2)
        self.assertIn("MAX ACTIONS PER REPLY: 2", r.client.calls[0][0])

    def test_batch_stops_before_submit_and_declining_executes_nothing_more(self):
        r = Run([batch(fill(100, 300, "a"), fill(100, 500, "b"),
                       {"action": "ask_confirm", "x": 500, "y": 1000, "label": "送信"}, fill(100, 600, "c"))],
                confirm=False, keyboard_limit=1.0)
        self.assertEqual(r.res.status, "declined")
        self.assertEqual(r.ex.calls, [("tap", 100, 300), ("type", "a"), ("tap", 100, 500), ("type", "b")])
        self.assertEqual(len(r.asked), 1)

    def test_approved_submit_is_last_and_rest_is_dropped(self):
        r = Run([batch(fill(100, 300, "a"),
                       {"action": "ask_confirm", "x": 500, "y": 1000, "label": "応募する"}, fill(100, 600, "c")),
                 batch({"action": "done", "success": True})], confirm=True, keyboard_limit=1.0)
        self.assertEqual(r.ex.calls, [("tap", 100, 300), ("type", "a"), ("tap", 500, 1000)])
        self.assertTrue(any("dropping the rest" in l for l in r.logs))

    def test_forced_confirmation_for_a_plain_tap_in_a_batch(self):
        r = Run([batch(fill(100, 300, "a"), {"action": "tap", "x": 5, "y": 6, "label": "購入を確定する"})],
                confirm=False, keyboard_limit=1.0)
        self.assertEqual(r.res.status, "declined")
        self.assertEqual(r.ex.calls, [("tap", 100, 300), ("type", "a")])

    def test_fill_on_a_submit_button_needs_confirmation(self):
        r = Run([batch(fill(5, 6, "x", label="送信"))], confirm=False)
        self.assertEqual(r.res.status, "declined")
        self.assertEqual(r.ex.calls, [])

    def test_keyboard_guard_cuts_targets_under_the_keyboard(self):
        r = Run([batch(fill(100, 300, "a"), fill(100, 1000, "b"), fill(100, 2000, "c")),
                 batch({"action": "done", "success": True})], keyboard_limit=0.55)
        # y=1000 is within 0.55*2400=1320, y=2000 is not
        self.assertEqual(r.ex.calls, [("tap", 100, 300), ("type", "a"), ("tap", 100, 1000), ("type", "b")])
        self.assertTrue(any("under the keyboard" in l for l in r.logs))

    def test_keyboard_guard_not_applied_before_any_typing(self):
        r = Run([batch(fill(100, 2000, "a"), {"action": "done", "success": True})])
        self.assertIn(("tap", 100, 2000), r.ex.calls)

    def test_swipe_ends_the_batch(self):
        r = Run([batch(fill(100, 300, "a"), {"action": "swipe", "x1": 5, "y1": 1500, "x2": 5, "y2": 500},
                       fill(100, 400, "never")),
                 batch({"action": "done", "success": True})], keyboard_limit=1.0)
        self.assertEqual(r.ex.calls, [("tap", 100, 300), ("type", "a"), ("swipe", 5, 1500, 5, 500, 300)])
        self.assertTrue(any("screen changed" in l for l in r.logs))

    def test_back_ends_the_batch(self):
        r = Run([batch({"action": "back"}, fill(100, 400, "never")), batch({"action": "done", "success": True})])
        self.assertEqual(r.ex.calls, [("back",)])

    def test_done_after_fills_executes_fills_then_finishes(self):
        r = Run([batch(fill(100, 300, "a"), {"action": "done", "success": True, "message": "filled"})],
                keyboard_limit=1.0)
        self.assertEqual(r.res.status, "done")
        self.assertEqual(r.res.message, "filled")
        self.assertEqual(r.ex.calls, [("tap", 100, 300), ("type", "a")])

    def test_dry_run_prints_the_batch_and_executes_nothing(self):
        r = Run([batch(fill(100, 300, "a"), fill(100, 500, "b"))], dry_run=True)
        self.assertEqual(r.res.status, "dry_run")
        self.assertEqual(r.ex.calls, [])
        self.assertEqual(len(r.client.calls), 1)
        self.assertEqual(sum(1 for l in r.logs if "fill (" in l), 2)

    def test_identical_batches_are_stuck(self):
        same = batch(fill(100, 300, "a"))
        r = Run([same] * 4, keyboard_limit=1.0)
        self.assertEqual(r.res.status, "stuck")

    def test_invalid_batch_is_not_partly_executed(self):
        r = Run([batch(fill(100, 300, "a"), {"action": "nope"}), batch(fill(100, 300, "a"), fill(1, 1, ""))])
        self.assertEqual(r.res.status, "failed")
        self.assertEqual(r.ex.calls, [])

    def test_single_action_reply_still_works(self):
        r = Run([act(action="tap", x=5, y=6, label="次へ"), act(action="done", success=True)])
        self.assertEqual(r.ex.calls, [("tap", 5, 6)])

    def test_termux_foreground_done_in_a_batch_is_ignored(self):
        fgs = ["com.termux", "com.brave.browser"]
        r = Run([batch(fill(100, 300, "a"), {"action": "done", "success": True}),
                 batch({"action": "done", "success": True})], foreground=lambda: fgs.pop(0))
        self.assertEqual(r.ex.calls, [])
        self.assertEqual(r.res.status, "done")

    def test_prompt_mentions_batching(self):
        self.assertIn("fill", agent.INSTRUCTIONS)
        self.assertIn('"actions"', agent.INSTRUCTIONS)
        self.assertIn("keyboard", agent.INSTRUCTIONS)


class Scaling(unittest.TestCase):
    def prep(self, data=b"\xff\xd8jpeg"):
        return imaging.Prepared(data, "image/jpeg", 540, 1200, 1080, 2400, "test")

    def test_coordinates_are_mapped_back_and_image_sent_as_jpeg(self):
        r = Run([batch(fill(270, 600, "a", "n"), {"action": "tap", "x": 539, "y": 1199, "label": "x"}),
                 batch({"action": "done", "success": True})],
                prepare=lambda png: self.prep(), keyboard_limit=1.0)
        self.assertEqual(r.ex.calls[0], ("tap", 540, 1200))
        self.assertEqual(r.ex.calls[2], ("tap", 1078, 2398))  # 539*2 = 1078, 1199*2 = 2398
        prompt, kw = r.client.calls[0]
        self.assertIn("540x1200", prompt)
        self.assertEqual(kw["image_mime"], "image/jpeg")
        self.assertEqual(kw["images"], [b"\xff\xd8jpeg"])

    def test_validation_uses_the_sent_size(self):
        r = Run([batch(fill(700, 600, "a")), batch(fill(700, 600, "a"))], prepare=lambda png: self.prep())
        self.assertEqual(r.res.status, "failed")  # 700 > 539 in the downscaled image
        self.assertEqual(r.ex.calls, [])

    def test_keyboard_limit_uses_real_height(self):
        r = Run([batch(fill(100, 100, "a"), fill(100, 900, "b")), batch({"action": "done", "success": True})],
                prepare=lambda png: self.prep(), keyboard_limit=0.55)
        # y=900 in a 1200-high image = 1800 real; limit = 1320 -> cut
        self.assertEqual(sum(1 for c in r.ex.calls if c[0] == "tap"), 1)

    def test_scale_action_clamps(self):
        a = agent.Action("tap", x=539, y=1199)
        b = agent.scale_action(a, self.prep())
        self.assertEqual((b.x, b.y), (1078, 2398))
        c = agent.scale_action(agent.Action("swipe", x=0, y=0, x2=539, y2=1199), self.prep())
        self.assertEqual((c.x2, c.y2), (1078, 2398))
        self.assertIs(agent.scale_action(a, None), a)

    def test_ask_kwargs_reach_the_client(self):
        r = Run([batch({"action": "done", "success": True})], ask_kwargs={"reasoning_effort": "none"})
        self.assertEqual(r.client.calls[0][1]["reasoning_effort"], "none")


class Timings(unittest.TestCase):
    def test_per_step_and_total_timings(self):
        t = [0.0]

        def clock():
            t[0] += 0.25
            return t[0]
        r = Run([batch(fill(100, 300, "a")), batch({"action": "done", "success": True})],
                clock=clock, keyboard_limit=1.0)
        lines = [l for l in r.logs if "timing:" in l]
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"\[1/30\] timing: capture \d+\.\ds, prepare \d+\.\ds, api \d+\.\ds, exec \d+\.\ds \(1 action\)")
        self.assertIn("(0 actions)", lines[1])
        for k in ("capture", "prepare", "api", "exec", "total", "actions"):
            self.assertIn(k, r.res.timings)
        self.assertGreater(r.res.timings["total"], 0)
        self.assertEqual(r.res.timings["actions"], 1)


class Imaging(unittest.TestCase):
    def test_target_size(self):
        self.assertEqual(imaging.target_size(1080, 2400, 1024), (461, 1024))
        self.assertEqual(imaging.target_size(2400, 1080, 1024), (1024, 461))
        self.assertEqual(imaging.target_size(500, 800, 1024), (500, 800))  # never upscaled
        self.assertEqual(imaging.target_size(1080, 2400, 0), (1080, 2400))

    def test_downscaler_with_injected_method(self):
        calls = []

        def fn(png, size, q):
            calls.append((size, q))
            return b"\xff\xd8fake"
        d = imaging.Downscaler(1024, 70, method=("fake", fn))
        p = d(real_png(1080, 2400))
        self.assertEqual((p.sent_w, p.sent_h, p.real_w, p.real_h, p.mime), (461, 1024, 1080, 2400, "image/jpeg"))
        self.assertTrue(p.scaled)
        self.assertEqual(calls, [((461, 1024), 70)])
        self.assertEqual(d.method_name, "fake")

    def test_quality_is_clamped(self):
        self.assertEqual(imaging.Downscaler(1024, 500).quality, 100)
        self.assertEqual(imaging.Downscaler(1024, -4).quality, 1)

    def test_no_tool_falls_back_to_png_and_hints_once(self):
        logs = []
        d = imaging.Downscaler(1024, 70, log=logs.append, method=None)
        png = real_png(64, 64)
        p = d(png)
        d(png)
        self.assertEqual((p.data, p.mime, p.scaled), (png, "image/png", False))
        self.assertEqual(len(logs), 1)
        self.assertIn("python-pillow", logs[0])

    def test_failure_and_non_jpeg_fall_back(self):
        png = real_png(64, 64)
        logs = []

        def boom(*a):
            raise RuntimeError("bad")
        p = imaging.Downscaler(32, 70, log=logs.append, method=("x", boom))(png)
        self.assertEqual(p.mime, "image/png")
        self.assertTrue(logs)
        p = imaging.Downscaler(32, 70, method=("x", lambda *a: b"not a jpeg"))(png)
        self.assertEqual(p.mime, "image/png")

    def test_disabled(self):
        png = real_png(64, 64)
        p = imaging.Downscaler(0, 70, method=("x", lambda *a: b"\xff\xd8"))(png)
        self.assertEqual(p.mime, "image/png")

    def test_bogus_png_data_does_not_crash_real_tools(self):
        p = imaging.Downscaler(1024, 70)(make_png())  # decodes to nothing: falls back
        self.assertEqual(p.mime, "image/png")

    def _check_real(self, method):
        png = real_png(1080, 2400)
        out = imaging.Downscaler(1024, 70, method=method)(png)
        self.assertEqual(out.mime, "image/jpeg")
        self.assertEqual((out.sent_w, out.sent_h), (461, 1024))
        self.assertTrue(out.data.startswith(b"\xff\xd8"))
        self.assertLess(len(out.data), len(png))
        try:
            from PIL import Image
        except ImportError:
            return
        import io
        im = Image.open(io.BytesIO(out.data))
        self.assertEqual(im.size, (461, 1024))

    def test_real_pillow(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")
        self._check_real(("pillow", imaging._pillow))

    def test_real_ffmpeg(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        self._check_real(("ffmpeg", imaging._ffmpeg))

    def test_real_imagemagick(self):
        b = shutil.which("magick") or shutil.which("convert")
        if not b:
            self.skipTest("ImageMagick not installed")
        self._check_real(("magick", imaging._magick(b)))


class Models(unittest.TestCase):
    def test_default_model_is_fast_and_documented(self):
        self.assertEqual(grok.DO_DEFAULT_MODEL, "grok-4.3")
        self.assertNotEqual(grok.DO_DEFAULT_MODEL, grok.DEFAULT_MODEL)

    def test_default_reasoning_effort(self):
        for model, want in [("grok-4.3", "none"), ("grok-4.3-latest", "none"), ("grok-4.7", "low"),
                            ("grok-4.6", "low"), ("grok-4.5", "low"),
                            ("grok-4.20-0309-non-reasoning", None), ("grok-4.20-multi-agent-0309", None),
                            ("something-else", None), ("", None)]:
            with self.subTest(model=model):
                self.assertEqual(grok.default_reasoning_effort(model), want)

    def test_payload_includes_reasoning_only_when_asked(self):
        c = grok.GrokClient(api_key="k", model="grok-4.3")
        self.assertNotIn("reasoning", c.build_payload("p"))
        pl = c.build_payload("p", reasoning_effort="none", images=[b"x"], image_mime="image/jpeg")
        self.assertEqual(pl["reasoning"], {"effort": "none"})
        self.assertTrue(pl["input"][0]["content"][1]["image_url"].startswith("data:image/jpeg;base64,"))

    def test_rejected_reasoning_setting_is_retried_without_it(self):
        c = grok.GrokClient(api_key="k", model="grok-4.20-0309-non-reasoning")
        seen = []

        def post(payload):
            seen.append(payload)
            if "reasoning" in payload:
                raise grok.GrokError('HTTP 400: {"error":"model does not support parameter reasoningEffort"}')
            return {"output_text": "ok"}
        c._post = post
        self.assertEqual(c.ask("p", reasoning_effort="low"), "ok")
        self.assertEqual(len(seen), 2)
        self.assertNotIn("reasoning", seen[1])

    def test_other_errors_are_not_swallowed(self):
        c = grok.GrokClient(api_key="k")

        def post(payload):
            raise grok.GrokError("HTTP 401: bad key")
        c._post = post
        with self.assertRaises(grok.GrokError):
            c.ask("p", reasoning_effort="none")


class CliSpeed(unittest.TestCase):
    def parse(self, *a):
        return build_parser().parse_args(["screen", "do", *a])

    def test_defaults(self):
        a = self.parse("g")
        self.assertEqual((a.delay, a.action_delay, a.max_batch, a.keyboard_limit), (0.5, 0.2, 8, 0.55))
        self.assertEqual((a.image_size, a.jpeg_quality, a.model, a.reasoning_effort), (1024, 70, None, None))

    def run_cli(self, *args, env=None):
        a = self.parse("g", "--dry-run", "--yes", "--no-profile", "--wait", "0", *args)
        fake = FakeClient([batch(fill(5, 6, "x"))])
        made = {}

        def factory(**kw):
            made.update(kw)
            return fake
        with patch.dict(os.environ, env or {}, clear=False), \
             patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", return_value=make_png()), \
             patch("termux_grok.grok.GrokClient", side_effect=factory), \
             patch("termux_grok.agent.foreground_app", return_value=None), \
             redirect_stderr(io.StringIO()) as err:
            os.environ.pop("XAI_DO_MODEL", None) if not env or "XAI_DO_MODEL" not in env else None
            rc = cmd_screen_do(a)
        return rc, made, fake, err.getvalue()

    def test_default_model_and_reasoning_none(self):
        rc, made, fake, err = self.run_cli(env={"XAI_MODEL": "grok-4.7"})
        self.assertEqual(rc, 0)
        self.assertEqual(made["model"], "grok-4.3")  # XAI_MODEL is not used for screen do
        self.assertEqual(fake.calls[0][1]["reasoning_effort"], "none")
        self.assertIn("model: grok-4.3, reasoning: none", err)
        self.assertIn("timing total", err)

    def test_model_flag_and_env(self):
        rc, made, fake, err = self.run_cli("--model", "grok-4.20-0309-non-reasoning")
        self.assertEqual(made["model"], "grok-4.20-0309-non-reasoning")
        self.assertNotIn("reasoning_effort", fake.calls[0][1])
        rc, made, fake, err = self.run_cli(env={"XAI_DO_MODEL": "grok-4.6"})
        self.assertEqual(made["model"], "grok-4.6")
        self.assertEqual(fake.calls[0][1]["reasoning_effort"], "low")

    def test_reasoning_override_and_omit(self):
        rc, made, fake, err = self.run_cli("--reasoning-effort", "medium")
        self.assertEqual(fake.calls[0][1]["reasoning_effort"], "medium")
        rc, made, fake, err = self.run_cli("--reasoning-effort", "omit")
        self.assertNotIn("reasoning_effort", fake.calls[0][1])

    def test_full_png_when_image_size_zero(self):
        rc, made, fake, err = self.run_cli("--image-size", "0")
        self.assertEqual(fake.calls[0][1]["image_mime"], "image/png")
        self.assertIn("full PNG", err)

    def test_bad_values(self):
        for args in (["--max-batch", "0"], ["--keyboard-limit", "2"], ["--jpeg-quality", "0"], ["--image-size", "-1"]):
            with self.subTest(args=args):
                a = self.parse("g", "--no-profile", *args)
                with self.assertRaises(SystemExit):
                    cmd_screen_do(a)


if __name__ == "__main__":
    unittest.main()
