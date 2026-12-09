"""v0.1.4: UI-tree targeting, reliable typing, keyboard handling, passwords, fast capture."""
import io
import json
import os
import struct
import sys
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import uisim  # noqa: E402
from test_agent import FakeClient, FakeExecutor, act, make_png  # noqa: E402
from termux_grok import agent, imaging, profiles, uitree  # noqa: E402
from termux_grok.cli import build_parser, cmd_screen_do  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


def batch(*items):
    return json.dumps({"actions": list(items)}, ensure_ascii=False)


def ids_by_rid(tree):
    return {e.rid: e.id for e in tree.elements if e.rid}


class Tree(unittest.TestCase):
    def tree(self, name="ui_brave_form.xml"):
        return uitree.build_tree(fixture(name), 1080, 2400)

    def test_webview_form_fields_labels_and_passwords(self):
        t = self.tree()
        f = {e.rid: e for e in t.fields}
        self.assertEqual(list(f), ["name", "kana", "email", "email_confirm", "password", "password_confirm", "tel"])
        self.assertTrue(f["name"].label.startswith("お名前"))
        self.assertTrue(f["kana"].label.startswith("お名前(フリガナ)"))
        self.assertEqual(f["email_confirm"].label, "メールアドレス確認")
        self.assertTrue(f["password"].is_password and f["password_confirm"].is_password)
        self.assertFalse(f["email"].is_password)
        self.assertEqual(f["tel"].position, "below")

    def test_address_bar_is_not_a_form_field_and_url_not_leaked(self):
        t = self.tree()
        self.assertNotIn("url_bar", [e.rid for e in t.fields])
        self.assertNotIn("SECRET123", uitree.format_elements(t))

    def test_exact_centre_inside_the_input_box_not_the_label(self):
        t = self.tree()
        name = [e for e in t.fields if e.rid == "name"][0]
        rects, labels, _ = uisim.layout(0)
        self.assertEqual(name.center, ((rects["name"][0] + rects["name"][2]) // 2, (rects["name"][1] + rects["name"][3]) // 2))
        self.assertFalse(uisim.inside(labels["name"], *name.center))

    def test_buttons_and_checkbox_label(self):
        t = self.tree()
        labels = {e.label: e.kind for e in t.elements if e.kind != "field"}
        self.assertEqual(labels.get("確認画面へ進む"), "button")
        self.assertEqual(labels.get("利用規約に同意する"), "check")

    def test_keyboard_resizes_viewport(self):
        t = self.tree("ui_brave_form_keyboard.xml")
        self.assertEqual(t.viewport[3], 1330)
        f = {e.rid: e for e in t.fields}
        self.assertTrue(t.is_reachable(f["email"]))
        self.assertFalse(t.is_reachable(f["tel"]))
        self.assertFalse(t.is_reachable(f["name"]))   # scrolled above
        self.assertTrue(f["email_confirm"].focused)
        self.assertEqual(f["name"].value, "山田 太郎")
        self.assertIn("focused", uitree.format_elements(t))

    def test_empty_webview_and_tty_banner(self):
        t = self.tree("ui_brave_empty_webview.xml")
        self.assertTrue(t.looks_empty_webview())
        self.assertEqual(t.fields, [])

    def test_native_app_uses_hint_as_label(self):
        t = self.tree("ui_native_login.xml")
        f = t.fields
        self.assertEqual([e.label for e in f], ["メールアドレス", "パスワード"])
        self.assertTrue(f[1].is_password)
        self.assertIn("ログイン", [e.label for e in t.elements if e.kind == "button"])

    def test_bad_dumps(self):
        for bad in ("", "ERROR: could not get idle state.", "<hierarchy><node"):
            with self.assertRaises(uitree.UiTreeError):
                uitree.parse_dump(bad)

    def test_value_checks(self):
        self.assertTrue(uitree.value_matches("山田 太郎", "山田　太郎"))
        self.assertTrue(uitree.value_matches("090-0000-0001", "09000000001"))
        self.assertFalse(uitree.value_matches("taro@example.com", "TempPass123TempPass123"))
        self.assertTrue(uitree.masked_matches("abcd1234", "••••••••"))
        self.assertFalse(uitree.masked_matches("abcd1234", "•••"))
        self.assertIsNone(uitree.masked_matches("abcd1234", ""))


class RawCapture(unittest.TestCase):
    def raw(self, w, h, fmt=1, header=16, px=b"\x10\x20\x30\xff"):
        hdr = struct.pack("<III", w, h, fmt) + (b"\x00\x00\x00\x00" if header == 16 else b"")
        return hdr + px * (w * h)

    def test_parse_12_and_16_byte_headers(self):
        for header in (12, 16):
            f = imaging.parse_raw_screencap(self.raw(4, 3, header=header))
            self.assertEqual((f.width, f.height, f.fmt, len(f.data)), (4, 3, "RGBA", 48))

    def test_bgra_and_png_roundtrip(self):
        f = imaging.parse_raw_screencap(self.raw(2, 2, fmt=5, px=b"\x30\x20\x10\xff"))
        png = imaging.raw_to_png(f)
        self.assertEqual(imaging.png_dimensions(png), (2, 2))
        self.assertEqual(f.rgba()[:4], b"\x10\x20\x30\xff")

    def test_rejects_garbage(self):
        for bad in (b"", b"\x00" * 20, struct.pack("<III", 4, 3, 99) + b"\x00" * 52, self.raw(4, 3)[:-10]):
            with self.assertRaises(ValueError):
                imaging.parse_raw_screencap(bad)

    def test_downscaler_accepts_raw_frames(self):
        f = imaging.parse_raw_screencap(self.raw(40, 80))
        p = imaging.Downscaler(20, 70, method=None)(f)   # no tool: PNG built locally
        self.assertEqual((p.mime, p.real_w, p.real_h), ("image/png", 40, 80))
        try:
            import PIL  # noqa: F401
        except Exception:
            return
        p = imaging.Downscaler(20, 70)(f)
        self.assertEqual((p.mime, p.sent_w, p.sent_h, p.real_w, p.real_h), ("image/jpeg", 10, 20, 40, 80))


class ParseIds(unittest.TestCase):
    def test_id_targets(self):
        acts = agent.parse_actions(batch({"type": "fill", "id": 3, "text": "x"}, {"type": "tap", "id": "#4"}),
                                   1024, 1024, ids={3, 4})
        self.assertEqual([(a.kind, a.id, a.x) for a in acts], [("fill", 3, None), ("tap", 4, None)])

    def test_unknown_id_or_no_tree(self):
        with self.assertRaises(agent.ActionError):
            agent.parse_actions(batch({"type": "fill", "id": 9, "text": "x"}), 1024, 1024, ids={1})
        with self.assertRaises(agent.ActionError):
            agent.parse_actions(batch({"type": "fill", "id": 1, "text": "x"}), 1024, 1024)

    def test_secret_fill_ignores_model_text(self):
        a = agent.parse_actions(batch({"type": "fill", "id": 1, "secret": "password", "text": "TempPass123"}),
                                10, 10, ids={1})[0]
        self.assertEqual((a.secret, a.text), ("password", ""))

    def test_coordinates_validated_in_image_space(self):
        with self.assertRaises(agent.ActionError) as cm:
            agent.parse_actions(batch({"type": "tap", "x": 94, "y": 1195}), 461, 1024)
        self.assertIn("1195", str(cm.exception))


class Sim:
    """run_agent against the FakeBrave simulator."""

    def __init__(self, replies, device=None, **kw):
        self.dev = device or uisim.FakeBrave()
        self.client = FakeClient(replies)
        self.logs, self.asked = [], []
        confirm = kw.pop("confirm", False)

        def ask(q):
            self.asked.append(q)
            return confirm
        self.res = agent.run_agent(
            "フォームを入力", client=self.client, observe=self.dev.observe, dump_ui=self.dev.dump_ui,
            executor=self.dev, confirm=ask, sleep=lambda s: None, log=self.logs.append,
            delay=0, action_delay=0, **kw)

    @property
    def text(self):
        return "\n".join(self.logs) + "\n".join(self.res.history) + "".join(c[0] for c in self.client.calls)


def form_ids():
    return ids_by_rid(uitree.build_tree(uisim.brave_form(), 1080, 2400))


def full_form_batch(password_text=None):
    i = form_ids()
    pw = {"secret": "password"} if password_text is None else {"text": password_text}
    return batch(
        {"type": "fill", "id": i["name"], "text": "山田 太郎"},
        {"type": "fill", "id": i["kana"], "text": "ヤマダ タロウ"},
        {"type": "fill", "id": i["email"], "text": "taro@example.com"},
        {"type": "fill", "id": i["email_confirm"], "text": "taro@example.com"},
        {"type": "fill", "id": i["password"], **pw},
        {"type": "fill", "id": i["password_confirm"], **pw},
        {"type": "fill", "id": i["tel"], "text": "09000000001"},
    )


DONE = act(type="done", success=True, message="入力しました")


class TreeLoop(unittest.TestCase):
    def test_the_phone_failure_is_fixed(self):
        s = Sim([full_form_batch(), DONE])
        v = s.dev.values
        self.assertEqual(v.get("name"), "山田 太郎")
        self.assertEqual(v.get("kana"), "ヤマダ タロウ")
        self.assertEqual(v.get("email"), "taro@example.com")
        self.assertEqual(v.get("email_confirm"), "taro@example.com")
        self.assertEqual(v.get("tel"), "09000000001")
        self.assertNotIn("password", v)                     # skipped, not invented
        self.assertEqual(s.res.status, "done")
        self.assertEqual(s.res.skipped, ["パスワード / 半角英数字8文字以上", "パスワード確認"])
        self.assertIn("Password fields left for you", s.res.message)
        taps = [c for c in s.dev.calls if c[0] == "tap"]
        self.assertTrue(all(c[1] == 540 for c in taps))      # centre of the input box, never x=94 on the label
        self.assertNotIn(("back",), s.dev.calls[:1])
        self.assertFalse(s.dev.navigated_back)

    def test_prompt_has_elements_and_password_rule(self):
        s = Sim([full_form_batch(), DONE])
        p = s.client.calls[0][0]
        self.assertIn("UI ELEMENTS", p)
        self.assertIn('field "メールアドレス確認"', p)
        self.assertIn("PASSWORDS: not allowed", p)
        self.assertIn("id", s.client.calls[0][1]["instructions"])

    def test_field_below_keyboard_is_reached_by_hiding_keyboard(self):
        s = Sim([full_form_batch(), DONE])
        self.assertIn(("back",), s.dev.calls)                # keyboard hidden (it was up)
        self.assertTrue(any("hiding the keyboard" in l or "scrolling" in l for l in s.logs))
        self.assertFalse(any("batch stopped" in l for l in s.logs))

    def test_model_text_for_password_field_is_never_typed(self):
        s = Sim([full_form_batch(password_text="TempPass123"), DONE])
        self.assertNotIn("password", s.dev.values)
        self.assertFalse(any(c == ("type", "TempPass123") for c in s.dev.calls))

    def test_allow_passwords_types_profile_secret_only_locally(self):
        s = Sim([full_form_batch(), DONE], secrets={"password": "s3cret-Pass"}, allow_passwords=True)
        self.assertEqual(s.dev.values["password"], "s3cret-Pass")
        self.assertEqual(s.dev.values["password_confirm"], "s3cret-Pass")
        self.assertNotIn("s3cret-Pass", s.text)              # not in logs, history or prompts
        self.assertEqual(s.res.skipped, [])
        self.assertIn("PASSWORDS: the CLI has one", s.client.calls[0][0])

    def test_secret_without_allow_flag_is_not_used(self):
        s = Sim([full_form_batch(), DONE], secrets={"password": "s3cret-Pass"}, allow_passwords=False)
        self.assertNotIn("password", s.dev.values)

    def test_missed_focus_is_detected_repaired_and_retried(self):
        dev = uisim.FakeBrave()
        i = form_ids()
        r = batch({"type": "fill", "id": i["name"], "text": "山田 太郎"},
                  {"type": "fill", "id": i["kana"], "text": "ヤマダ タロウ"})
        dev_ = dev

        orig_tap = dev_.tap
        state = {"n": 0}

        def tap(x, y):   # the 2nd tap (kana) is ignored once: text goes into "name" like on the phone
            state["n"] += 1
            if state["n"] == 2:
                dev_.calls.append(("tap", x, y))
                return
            orig_tap(x, y)
        dev_.tap = tap
        s = Sim([r, DONE], device=dev_)
        self.assertEqual(dev.values["name"], "山田 太郎")
        self.assertEqual(dev.values["kana"], "ヤマダ タロウ")
        self.assertTrue(any("instead of the typed value" in l for l in s.logs))

    def test_existing_text_is_cleared_first(self):
        dev = uisim.FakeBrave(values={"email": "old@example.com"})
        i = form_ids()
        s = Sim([batch({"type": "fill", "id": i["email"], "text": "taro@example.com"}), DONE], device=dev)
        self.assertEqual(dev.values["email"], "taro@example.com")
        self.assertIn(("clear", len("old@example.com") + 4), dev.calls)   # v0.1.8: + 4, then read back
        self.assertEqual(s.res.status, "done")

    def test_field_that_never_takes_text_fails_with_bounded_retries(self):
        dev = uisim.FakeBrave()
        dev.type_text = lambda t: dev.calls.append(("type", t))   # typing has no effect
        i = form_ids()
        s = Sim([batch({"type": "fill", "id": i["name"], "text": "山田 太郎"},
                       {"type": "fill", "id": i["kana"], "text": "ヤマダ タロウ"}), DONE], device=dev,
                auto_scroll=False)
        # v0.1.5 checks a group of fields with one dump, so the 2nd field is typed too; both fail,
        # retries are bounded
        self.assertGreaterEqual(sum("FAILED" in h for h in s.res.history), 2)
        self.assertLessEqual(sum(1 for c in dev.calls if c == ("type", "ヤマダ タロウ")), 3)

    def test_risky_by_element_label_even_if_model_says_otherwise(self):
        dev = uisim.FakeBrave(submit_label="送信する")
        t = uitree.build_tree(uisim.brave_form(submit_label="送信する"), 1080, 2400)
        sid = [e.id for e in t.elements if e.label == "送信する"][0]
        s = Sim([batch({"type": "tap", "id": sid, "label": "next"})], device=dev, confirm=False)
        self.assertEqual(s.res.status, "declined")
        self.assertIn("送信する", s.asked[0])
        self.assertFalse(any(c[0] == "tap" for c in dev.calls))

    def test_empty_first_dump_is_retried(self):
        dev = uisim.FakeBrave(empty_first_dump=True)
        s = Sim([full_form_batch(), DONE], device=dev)
        self.assertIn("UI ELEMENTS (from", s.client.calls[0][0])
        self.assertEqual(dev.values.get("name"), "山田 太郎")

    def test_history_uses_labels_and_results(self):
        s = Sim([full_form_batch(), DONE])
        h = "\n".join(s.res.history)
        self.assertIn("value checked OK", h)
        self.assertIn("password field", h)

    def test_no_verify_fills_without_reading_back_each_field(self):
        s = Sim([full_form_batch(), DONE], verify=False)
        self.assertEqual(s.dev.values.get("name"), "山田 太郎")
        self.assertEqual(s.dev.values.get("tel"), "09000000001")
        self.assertLess(s.dev.dumps, 7)

    def test_dry_run_executes_nothing(self):
        dev = uisim.FakeBrave()
        client = FakeClient([full_form_batch()])
        res = agent.run_agent("g", client=client, observe=dev.observe, dump_ui=dev.dump_ui, executor=None,
                              dry_run=True, sleep=lambda s: None, log=lambda s: None)
        self.assertEqual(res.status, "dry_run")
        self.assertEqual(dev.calls, [])


class CoordinateFallback(unittest.TestCase):
    def test_no_tree_uses_image_space_and_history_stays_in_image_space(self):
        prep = imaging.Prepared(b"x", "image/jpeg", 461, 1024, 1080, 2400, "pillow")
        client = FakeClient([batch({"type": "fill", "x": 230, "y": 500, "text": "abc", "label": "名前"}),
                             act(type="done", success=True)])
        ex = FakeExecutor()
        res = agent.run_agent("g", client=client, capture=lambda: make_png(), executor=ex, prepare=lambda p: prep,
                              sleep=lambda s: None, log=lambda s: None, dump_ui=lambda: None, keyboard_limit=1.0)
        self.assertIn("UI ELEMENTS: (not available", client.calls[0][0])
        self.assertIn("461x1024", client.calls[0][0])
        self.assertIn(("tap", 539, 1172), ex.calls)                 # mapped to real pixels
        self.assertIn("fill (230,500)", client.calls[1][0])         # history in the model's own space
        self.assertNotIn("1172", client.calls[1][0])
        self.assertEqual(res.status, "done")

    def test_keyboard_hidden_instead_of_stopping_when_known(self):
        class Ex(FakeExecutor):
            kb = True

            def keyboard_shown(self):
                return self.kb

            def back(self):
                self.kb = False
                super().back()
        ex = Ex()
        client = FakeClient([batch({"type": "fill", "x": 10, "y": 100, "text": "a"},
                                   {"type": "fill", "x": 10, "y": 2000, "text": "b"}), act(type="done", success=True)])
        logs = []
        agent.run_agent("g", client=client, capture=lambda: make_png(), executor=ex, sleep=lambda s: None,
                        log=logs.append)
        self.assertIn(("back",), ex.calls)
        self.assertIn(("type", "b"), ex.calls)

    def test_password_label_skipped_in_coordinate_mode(self):
        ex = FakeExecutor()
        client = FakeClient([batch({"type": "fill", "x": 10, "y": 100, "text": "TempPass123", "label": "パスワード"}),
                             act(type="done", success=True)])
        res = agent.run_agent("g", client=client, capture=lambda: make_png(), executor=ex, sleep=lambda s: None,
                              log=lambda s: None)
        self.assertEqual(ex.calls, [])
        self.assertEqual(res.skipped, ["パスワード"])


class Device(unittest.TestCase):
    class Shell:
        def __init__(self, outputs=None):
            self.cmds, self.outputs = [], dict(outputs or {})

        def run(self, cmd):
            self.cmds.append(cmd)
            for k, v in self.outputs.items():
                if k in cmd:
                    return v
            return ""

    def test_clear_field_and_keyboard_state(self):
        sh = self.Shell({"dumpsys input_method": "  mInputShown=true mShowRequested=true\n"})
        ex = agent.RishExecutor(sh, clipboard_set=lambda t: None)
        ex.clear_field(3)
        self.assertIn("input keyevent 123 67 67 67 67", sh.cmds[0])
        self.assertTrue(ex.keyboard_shown())
        self.assertTrue(ex.hide_keyboard())
        self.assertIn("input keyevent 4", sh.cmds[-1])

    def test_hide_keyboard_never_presses_back_when_unknown(self):
        sh = self.Shell({"dumpsys input_method": ""})
        ex = agent.RishExecutor(sh, clipboard_set=lambda t: None)
        self.assertIsNone(ex.keyboard_shown())
        self.assertFalse(ex.hide_keyboard())
        self.assertFalse(any("keyevent 4" in c for c in sh.cmds))

    def test_observe_raw_capture_and_tree_in_one_shell_call(self):
        xml = fixture("ui_native_login.xml")
        sh = self.Shell({"screencap": "__SCAP__0\n" + xml + "\n"})
        ex = agent.RishExecutor(sh, clipboard_set=lambda t: None)
        raw = struct.pack("<IIII", 2, 2, 1, 0) + b"\x01\x02\x03\xff" * 4
        with patch("termux_grok.shizuku.read_local_copy", return_value=raw), \
             patch("termux_grok.shizuku.screencap_png") as png:
            frame, got = ex.observe(True)
        png.assert_not_called()
        self.assertIsInstance(frame, imaging.RawFrame)
        self.assertIn("<hierarchy", got)
        self.assertEqual(len(sh.cmds), 1)
        self.assertIn("screencap /sdcard/Download/.termux_grok_screen.raw &", sh.cmds[0])
        self.assertIn("uiautomator dump", sh.cmds[0])
        self.assertNotIn("screencap -p", sh.cmds[0])

    def test_observe_falls_back_to_png_when_download_unreadable(self):
        sh = self.Shell({"screencap": "__SCAP__0\n"})
        ex = agent.RishExecutor(sh, clipboard_set=lambda t: None)
        with patch("termux_grok.shizuku.read_local_copy", side_effect=RuntimeError("Permission denied")), \
             patch("termux_grok.shizuku.screencap_png", return_value=make_png()):
            frame, _ = ex.observe(False)
            self.assertEqual(frame[:4], b"\x89PNG")
            self.assertIn("PNG route", ex.take_note())
            frame, _ = ex.observe(False)   # stays on the PNG route
        self.assertEqual(sum("screencap /sdcard" in c for c in sh.cmds), 1)

    def test_type_secret_clears_clipboard(self):
        clip = []
        ex = agent.RishExecutor(self.Shell(), clipboard_set=clip.append)
        ex.type_secret("パス123")
        self.assertEqual(clip, ["パス123", ""])

    def test_rish_run_keeps_output_without_trailing_newline(self):
        from termux_grok import shizuku

        class P:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = io.StringIO("<hierarchy/>" + shizuku.MARK + "\n")
        r = shizuku.Rish.__new__(shizuku.Rish)
        r._p = P()
        self.assertEqual(r.run("cat x"), "<hierarchy/>")


class Secrets(unittest.TestCase):
    def test_split_secrets(self):
        text, sec = profiles.split_secrets("氏名: 山田 太郎\npassword: abc123\nメールアドレス: taro@example.com")
        self.assertEqual(sec, {"password": "abc123"})
        self.assertNotIn("abc123", text)
        text, sec = profiles.split_secrets("パスワード：xyz")
        self.assertEqual((text, sec), (None, {"password": "xyz"}))
        self.assertEqual(profiles.split_secrets("氏名: a"), ("氏名: a", {}))

    def run_cli(self, profile_text, *extra):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "taro")
        with open(p, "w", encoding="utf-8") as f:
            f.write(profile_text)
        os.chmod(p, 0o600)
        a = build_parser().parse_args(["screen", "do", "g", "--yes", "--dry-run", "--profile", p, *extra])
        fake = FakeClient([act(type="tap", x=5, y=6, label="次へ")])
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", return_value=make_png()), \
             patch("termux_grok.agent.oneshot_dump_ui", return_value=None), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.foreground_app", return_value=None), \
             patch("termux_grok.agent.countdown"), \
             redirect_stderr(io.StringIO()) as err:
            rc = cmd_screen_do(a)
        return rc, fake, err.getvalue()

    def test_password_line_never_sent(self):
        rc, fake, err = self.run_cli("氏名: 山田 太郎\npassword: abc123\n")
        self.assertEqual(rc, 0)
        self.assertNotIn("abc123", fake.calls[0][0])
        self.assertIn("山田 太郎", fake.calls[0][0])
        self.assertIn("--allow-passwords", err)
        self.assertNotIn("abc123", err)

    def test_allow_passwords_needs_a_password_line(self):
        with self.assertRaises(SystemExit):
            self.run_cli("氏名: 山田 太郎\n", "--allow-passwords")

    def test_flags_parse(self):
        a = build_parser().parse_args(["screen", "do", "g", "--no-ui-tree", "--no-verify", "--allow-passwords"])
        self.assertTrue(a.no_ui_tree and a.no_verify and a.allow_passwords)


if __name__ == "__main__":
    unittest.main()
