"""v0.1.8: password detection by the node itself, a clear that works, no appending, a final re-check,
and the vibration at the end of `screen do`.

Fixtures and the simulator are synthetic (modelled on a phone recording); nothing here was run on a phone.
"""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import brave_sim  # noqa: E402
import test_v017 as v17  # noqa: E402
from test_v015 import prep  # noqa: E402
from termux_grok import agent, uitree  # noqa: E402
from termux_grok.cli import build_parser, cmd_screen_do  # noqa: E402
from termux_grok.filler import Entry, Registry, TreeSession, MAX_ATTEMPTS  # noqa: E402
from uisim import doc, node  # noqa: E402

W, H = 1080, 2400


def shop(**kw):
    kw.setdefault("label_after", True)
    kw.setdefault("rids", False)
    return brave_sim.BraveSim(layout="shop", **kw)


def tree_of(items):
    web = node("android.webkit.WebView", (0, 212, W, 2160), scrollable=True,
               children=(node("android.view.View", (0, 212, W, 2160), children=tuple(items)),))
    return uitree.build_tree(doc(node("android.widget.FrameLayout", (0, 0, W, H), children=(web,))), W, H)


class PasswordDetection(unittest.TestCase):
    def box(self, label, y, **kw):
        return [node("android.widget.TextView", (40, y, 600, y + 50), text=label),
                node("android.widget.EditText", (40, y + 60, 1040, y + 170), **kw)]

    def test_email_confirmation_is_not_a_password_field(self):
        items = self.box("メールアドレス確認", 400, hint="password", rid="password_check") \
            + self.box("パスワード", 700, password=True) + self.box("パスワード確認", 1000)
        t = tree_of(items)
        got = {e.label: e.is_password for e in t.elements if e.kind == "field"}
        self.assertFalse(got["メールアドレス確認"])          # hint / id saying "password" do not count
        self.assertTrue(got["パスワード"])                  # the node says password="true"
        self.assertTrue(got["パスワード確認"])              # its own label says so

    def test_a_label_polluted_by_a_neighbouring_password_label_is_still_email(self):
        t = tree_of(self.box("メールアドレス確認 / パスワード", 400))
        self.assertFalse(t.elements[0].is_password)

    def test_only_the_node_attribute_makes_an_email_like_label_a_password(self):
        t = tree_of(self.box("メールアドレス", 400, password=True))
        self.assertTrue(t.elements[0].is_password)

    def test_registry_flag_follows_the_node_and_is_not_sticky(self):
        reg = Registry()
        a = tree_of(self.box("メールアドレス確認", 400, password=True))
        reg.assign(a)
        self.assertTrue(reg.get(a.elements[0].id).password)
        b = tree_of(self.box("メールアドレス確認", 400))
        reg.assign(b)
        self.assertFalse(reg.get(b.elements[0].id).password)

    def test_password_box_does_not_take_over_an_email_entry(self):
        reg = Registry()
        a = tree_of(self.box("メールアドレス確認", 400))
        reg.assign(a)
        sid = a.elements[0].id
        # the same place now holds a password box whose label text is gone
        b = tree_of([node("android.widget.EditText", (40, 460, 1040, 570), password=True)])
        reg.assign(b)
        self.assertNotEqual(b.elements[0].id, sid)

    def test_model_marking_email_field_secret_does_not_skip_it(self):
        class G(v17.ShopGrok):
            marked = 0

            def ask(self, prompt, **kw):
                r = json.loads(super().ask(prompt, **kw))
                for a in r.get("actions", []):
                    if a.get("label") == "メールアドレス確認" and self.marked < 1:
                        self.marked += 1
                        a["secret"] = "password"      # the model calls it a password, without text
                        a.pop("text", None)
                return json.dumps(r, ensure_ascii=False)
        sim, grok, res, logs = v17.run_shop(grok=G())
        self.assertEqual(sim.values.get("email2"), "taro@example.com", "\n".join(logs))
        self.assertNotIn("メールアドレス確認", res.skipped)
        self.assertEqual(sorted(res.skipped), ["パスワード", "パスワード確認"])
        self.assertTrue(any("is not a password field" in l for l in logs), "\n".join(logs))


class Clearing(unittest.TestCase):
    def check_values(self, sim, logs):
        v17.ShopEndToEnd().check_values(sim, logs)

    def test_ctrl_a_that_does_nothing_does_not_make_text_pile_up(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, ctrla_noop=True, city_autofill="千代田区千代田"))
        self.assertEqual(sim.values["city"], "千代田区", "\n".join(logs))
        self.assertEqual(sim.values["addr"], "千代田1-1")
        self.assertEqual(res.problems, [])

    def test_second_way_when_delete_only_works_on_a_selection(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, stubborn=True, city_autofill="千代田区千代田"))
        self.assertEqual(sim.values["city"], "千代田区", "\n".join(logs))
        self.assertTrue(any("trying another way" in l for l in logs), "\n".join(logs))

    def test_field_that_cannot_be_emptied_is_left_alone_and_reported(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, never_clear=True, city_autofill="千代田区千代田"))
        self.assertEqual(sim.values["city"], "千代田区千代田", "\n".join(logs))      # nothing appended
        self.assertFalse([t for rid, t in sim.inserts if rid == "city"])
        self.assertTrue(any("市区町村" in p for p in res.problems), res.problems)
        self.assertIn("could not empty", "\n".join(logs) + " ".join(res.history))
        self.assertIn("Left empty or not confirmed", res.message)

    def test_a_value_that_is_already_there_is_not_typed_again(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, city_autofill="千代田区"))
        self.assertEqual(sim.values["city"], "千代田区")
        self.assertFalse([t for rid, t in sim.inserts if rid == "city"], sim.inserts)

    def test_page_is_read_again_after_the_postal_code(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, city_autofill="千代田区"))
        self.assertTrue(any("postal code was entered" in l for l in logs), "\n".join(logs))
        self.check_values(sim, logs)

    def test_normalised_match_counts(self):
        # full-width / spaces are the same value
        self.assertTrue(uitree.value_matches("千代田1-1", "千代田１－１"))

    def test_every_value_still_right_with_all_the_trouble_at_once(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, ctrla_noop=True, city_autofill="千代田区千代田",
                                                 focus_delay=0.9))
        self.check_values(sim, logs)


class BoundedRetries(unittest.TestCase):
    def test_a_field_that_never_takes_the_text_is_given_up(self):
        class G(v17.ShopGrok):
            def ask(self, prompt, **kw):
                r = json.loads(super().ask(prompt, **kw))
                for a in r.get("actions", []):
                    if a.get("label") == "電話番号":
                        a["text"] = "abc"            # a digits-only field turns this into nothing
                self.calls_seen = getattr(self, "calls_seen", 0) + 1
                return json.dumps(r, ensure_ascii=False)
        sim, grok, res, logs = v17.run_shop(grok=G())
        tries = [t for rid, t in sim.inserts if rid == "tel"]
        self.assertLessEqual(len(tries), MAX_ATTEMPTS + 1, tries)
        self.assertTrue(any("電話番号" in p for p in res.problems), res.problems)
        self.assertTrue(any("Given up" in p or "given up" in p for p in grok.calls[-1:] + logs), "\n".join(logs))

    def test_entry_ledger_says_given_up(self):
        en = Entry(1, "field", "電話番号", "", 100, status="failed", note="the field shows ''", attempts=MAX_ATTEMPTS)
        self.assertTrue(en.gaveup)
        self.assertIn("Given up", en.ledger())
        self.assertFalse(Entry(1, "field", "x", "", 1, status="failed", attempts=1).gaveup)


class CoveredField(unittest.TestCase):
    def test_paste_lost_under_an_autofill_popup_is_done_again(self):
        sim, grok, res, logs = v17.run_shop(shop(popup=True, steal_first=("tel",)))
        self.assertEqual(sim.stolen, ["tel"])
        self.assertEqual(sim.values.get("tel"), "09000000001", "\n".join(logs))
        self.assertEqual(res.problems, [])

    def test_final_check_fills_a_field_that_was_never_confirmed(self):
        """The phone case: the check never saw the box (scrolled away -> "unverified"), it stayed empty."""
        sim = shop(popup=True, steal_first=("tel",))
        ex = agent.RishExecutor(sim, clipboard_set=sim.set_clipboard)
        tel = [it for it in sim.items if it.get("rid") == "tel"][0]
        sim.scroll = tel["y"] - 500
        tree = uitree.build_tree(sim.xml(), W, H)
        reg = Registry()
        reg.assign(tree)
        logs = []
        s = TreeSession(tree=tree, registry=reg, executor=ex, dump=ex.dump_ui, sleep=sim.sleep,
                        clock=sim.clock, log=logs.append)
        sid = [e.id for e in tree.elements if e.label == "電話番号"][0]
        s.fill(sid, "09000000001")
        # pretend the read-back never happened ("scrolled out of view before the check")
        s.pending.clear()
        en = reg.get(sid)
        en.status, en.note = "unverified", "scrolled out of view before the check"
        self.assertEqual(sim.values.get("tel", ""), "")
        self.assertTrue(reg.problems())
        s.sweep()
        self.assertEqual(sim.values.get("tel"), "09000000001", "\n".join(logs))
        self.assertEqual(reg.get(sid).status, "ok")
        self.assertTrue(any("[final] re-checking" in l for l in logs))
        self.assertNotIn("電話番号", [lab for lab, _ in reg.problems()])

    def test_report_names_the_field_and_why(self):
        reg = Registry()
        t = tree_of([node("android.widget.TextView", (40, 400, 600, 450), text="電話番号"),
                     node("android.widget.EditText", (40, 460, 1040, 570))])
        reg.assign(t)
        en = reg.get(t.elements[0].id)
        en.expected, en.status, en.note, en.required = "090", "unverified", "scrolled out of view before the check", True
        self.assertEqual(reg.problems(), [("電話番号", "scrolled out of view before the check")])


class LabelEcho(unittest.TestCase):
    def test_a_dropdowns_shown_value_is_not_part_of_the_label_of_the_box_below(self):
        # the log of the phone run: "都道府県 / 東京(23区内)" was a box's label
        items = [node("android.widget.TextView", (40, 500, 600, 550), text="都道府県"),
                 node("android.widget.Spinner", (900, 440, 1040, 480), text="東京(23区内)"),
                 node("android.widget.TextView", (40, 560, 800, 620), text="東京(23区内)"),   # drawn outside the Spinner
                 node("android.widget.EditText", (40, 640, 1040, 740), hint="例）渋谷区")]
        t = tree_of(items)
        label = [e.label for e in t.elements if e.kind == "field"][0]
        self.assertNotIn("東京", label)


class SaveUi(unittest.TestCase):
    def test_every_dump_is_kept_privately(self):
        import tempfile
        from termux_grok.cli import _save_ui_hooks
        d = os.path.join(tempfile.mkdtemp(), "ui")
        with redirect_stderr(io.StringIO()):
            obs, dump = _save_ui_hooks(d, lambda use_tree=True: ("frame", "<hierarchy/>"), lambda: "<hierarchy a='1'/>")
            obs(True)
            dump()
            obs(True)
        names = sorted(os.listdir(d))
        self.assertEqual(names, ["ui_0001.xml", "ui_0002.xml", "ui_0003.xml"])
        self.assertEqual(oct(os.stat(os.path.join(d, names[0])).st_mode & 0o777), "0o600")


class Vibrate(unittest.TestCase):
    def test_vibrates_and_toasts_when_termux_api_exists(self):
        calls = []
        sent = agent.notify_finished("termux-grok: done after 3 step(s)", run=lambda cmd, **k: calls.append(cmd),
                                     which=lambda n: "/bin/" + n)
        self.assertEqual(calls[0], ["termux-vibrate", "-d", "300"])
        self.assertEqual(calls[1][:2], ["termux-toast", "-s"])
        self.assertEqual(sent, ["termux-vibrate", "termux-toast"])

    def test_missing_termux_api_is_ignored(self):
        calls = []
        self.assertEqual(agent.notify_finished("x", run=lambda cmd, **k: calls.append(cmd), which=lambda n: None), [])
        self.assertEqual(calls, [])

    def test_a_failing_command_is_ignored(self):
        def boom(cmd, **k):
            raise OSError("no")
        self.assertEqual(agent.notify_finished("x", run=boom, which=lambda n: "/x"), [])

    def run_cli(self, *extra, rc_side=None):
        a = build_parser().parse_args(["screen", "do", "g", "--yes", "--dry-run", "--no-profile", *extra])
        fake = type("C", (), {"ask": lambda self, *a, **k: json.dumps({"type": "tap", "x": 5, "y": 6, "label": "n"}),
                              "calls": []})()
        notes = []
        with patch("termux_grok.shizuku.available", return_value=True), \
             patch("termux_grok.shizuku.screencap_png", side_effect=rc_side or (lambda: __import__("test_agent").make_png())), \
             patch("termux_grok.agent.oneshot_dump_ui", return_value=None), \
             patch("termux_grok.grok.GrokClient", return_value=fake), \
             patch("termux_grok.agent.foreground_app", return_value=None), \
             patch("termux_grok.agent.countdown"), \
             patch("termux_grok.agent.notify_finished", side_effect=lambda s, **k: notes.append(s)), \
             redirect_stderr(io.StringIO()):
            try:
                rc = cmd_screen_do(a)
            except BaseException as e:
                rc = e
        return rc, notes

    def test_flag(self):
        self.assertTrue(build_parser().parse_args(["screen", "do", "g", "--no-vibrate"]).no_vibrate)
        self.assertFalse(build_parser().parse_args(["screen", "do", "g"]).no_vibrate)

    def test_vibrates_at_the_end_of_a_run(self):
        rc, notes = self.run_cli()
        self.assertEqual(rc, 0)
        self.assertEqual(len(notes), 1)
        self.assertIn("dry_run", notes[0])

    def test_no_vibrate_turns_it_off(self):
        rc, notes = self.run_cli("--no-vibrate")
        self.assertEqual(notes, [])

    def test_vibrates_on_an_error_too(self):
        def boom():
            raise RuntimeError("screencap failed")
        rc, notes = self.run_cli(rc_side=boom)
        self.assertIsInstance(rc, BaseException)
        self.assertEqual(len(notes), 1)
        self.assertIn("error", notes[0])


if __name__ == "__main__":
    unittest.main()
