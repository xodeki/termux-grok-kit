"""v0.1.5: focus wait, clipboard-only typing, stable ids, whole-page scrolling, selects/radios."""
import json
import os
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import brave_sim  # noqa: E402
import uisim  # noqa: E402
from termux_grok import agent, imaging, uitree  # noqa: E402
from termux_grok.filler import Registry  # noqa: E402

PROFILE = {"お名前": "山田 太郎", "お名前（フリガナ）": "ヤマダ タロウ", "メールアドレス": "taro@example.com",
           "メールアドレス確認": "taro@example.com", "電話番号": "09000000001", "郵便番号": "1000001",
           "市区町村": "千代田区", "番地・建物名": "千代田1-1"}
LINE_RE = re.compile(r'^\[(\d+)\] (\w+) "([^"]*)"(.*)$')


class SmartGrok:
    """A scripted Grok that reads UI ELEMENTS like the real one is asked to."""

    def __init__(self, values=PROFILE, select=None, radio="希望しません", early_done=False, stale_id=None):
        self.values, self.select, self.radio = values, select or {"都道府県": "東京都"}, radio
        self.calls, self.early_done, self.stale_id = [], early_done, stale_id

    def ask(self, prompt, **kw):
        self.calls.append(prompt)
        acts = []
        if self.stale_id is not None and len(self.calls) == 3:
            acts.append({"type": "fill", "id": self.stale_id, "text": self.values["お名前"]})
        block = prompt.split("UI ELEMENTS (from", 1)[1].split("\n\n", 1)[0] if "UI ELEMENTS (from" in prompt else ""
        for ln in block.splitlines()[1:]:
            m = LINE_RE.match(ln.strip())
            if not m:
                continue
            sid, kind, label, rest = int(m.group(1)), m.group(2), m.group(3), m.group(4)
            if "[done" in rest or "left for the user" in rest:
                continue
            if kind == "field":
                if "PASSWORD" in rest:
                    acts.append({"type": "fill", "id": sid, "secret": "password", "label": label})
                elif label in self.values and f'value="{self.values[label]}"' not in rest:
                    acts.append({"type": "fill", "id": sid, "text": self.values[label], "label": label})
            elif kind == "select" and label in self.select and self.select[label] not in rest:
                acts.append({"type": "select", "id": sid, "option": self.select[label]})
            elif kind == "radio" and label == self.radio and "unchecked" in rest:
                acts.append({"type": "tap", "id": sid, "label": label})
        if self.early_done and len(self.calls) == 1:
            acts.append({"type": "done", "success": True, "message": "filled"})
        if not acts:
            if "end of the page has been reached" in prompt:
                return json.dumps({"type": "done", "success": True, "message": "all fields filled"})
            return json.dumps({"actions": [{"type": "wait", "seconds": 0}]})
        return json.dumps({"actions": acts[:12]}, ensure_ascii=False)


def prep(frame):
    return imaging.Prepared(b"img", "image/jpeg", 540, 1200, 1080, 2400, "test")


def run_sim(sim=None, grok=None, **kw):
    sim = sim or brave_sim.BraveSim()
    grok = grok or SmartGrok()
    ex = agent.RishExecutor(sim, clipboard_set=sim.set_clipboard)
    logs = []
    raw = sim.raw_frame()
    with patch("termux_grok.shizuku.read_local_copy", return_value=raw):
        res = agent.run_agent("会員登録フォームを入力して。送信は押さない", client=grok, observe=ex.observe,
                              dump_ui=ex.dump_ui, executor=ex, prepare=prep, sleep=sim.sleep, clock=sim.clock,
                              log=logs.append, confirm=lambda q: False, max_batch=12, **kw)
    return sim, grok, res, logs


class WholeForm(unittest.TestCase):
    def test_long_form_is_filled_correctly_end_to_end(self):
        sim, grok, res, logs = run_sim()
        v = sim.values
        for rid, want in [("name", "山田 太郎"), ("kana", "ヤマダ タロウ"), ("email", "taro@example.com"),
                          ("email2", "taro@example.com"), ("tel", "09000000001"), ("zip", "1000001"),
                          ("city", "千代田区"), ("street", "千代田1-1"), ("pref", "東京都")]:
            self.assertEqual(v.get(rid), want, f"{rid}: {v.get(rid)!r}\n" + "\n".join(logs))
        self.assertEqual(sim.radio.get("mag"), "希望しません")
        self.assertNotIn("pw", v)
        self.assertNotIn("pw2", v)
        self.assertEqual(res.status, "done", "\n".join(logs))
        self.assertIn("パスワード", res.message)
        self.assertFalse(sim.submitted)
        self.assertEqual(sim.typed_raw, [])           # never typed through the keyboard app

    def test_kana_field_gets_kana_not_the_previous_value(self):
        sim, _, _, _ = run_sim(brave_sim.BraveSim(focus_delay=0.8))
        self.assertEqual(sim.values.get("kana"), "ヤマダ タロウ")
        self.assertEqual(sim.values.get("name"), "山田 太郎")

    def test_scrolls_to_fields_below_and_reaches_end(self):
        sim, grok, res, logs = run_sim()
        self.assertTrue(any("scrolled down" in l for l in logs))
        self.assertTrue(any("end of the page" in l for l in logs))
        self.assertGreater(sim.scroll, 1000)

    def test_early_done_is_refused_until_the_end_of_the_page(self):
        sim, grok, res, logs = run_sim(grok=SmartGrok(early_done=True))
        self.assertTrue(any("has not been seen yet" in l for l in logs))
        self.assertEqual(sim.values.get("street"), "千代田1-1")
        self.assertEqual(res.status, "done")

    def test_verified_fields_are_not_filled_again(self):
        sim, grok, res, logs = run_sim()
        pastes = sum(c.count("input keyevent 279") for c in sim.cmds)
        self.assertEqual(pastes, 8)                   # 8 text fields, one paste each

    def test_ids_stay_stable_and_offscreen_ids_are_reached(self):
        # call 3 refers to "お名前" by the id from call 1 although it has scrolled away
        g = SmartGrok()
        first = run_sim(grok=SmartGrok())[1].calls[0]
        name_id = int(re.search(r'\[(\d+)\] field "お名前" ', first).group(1))
        g.stale_id = name_id
        sim, grok, res, logs = run_sim(grok=g)
        self.assertNotIn("is not in UI ELEMENTS", "\n".join(logs))
        self.assertTrue(any(f"#{name_id}" in l and "already filled" in l for l in logs))
        later = grok.calls[1]
        self.assertIn(f"[{name_id}] field \"お名前\"", later)   # still listed under SEEN EARLIER with the same id

    def test_per_field_cost_is_low(self):
        # simulated seconds (2.2 s per uiautomator dump, 0.12 s per shell command, focus after 0.5 s)
        sim, grok, res, logs = run_sim()
        steps = [(float(m.group(1)), int(m.group(2))) for m in
                 (re.search(r"exec ([\d.]+)s \((\d+) actions\)", l) for l in logs) if m and int(m.group(2))]
        first_t, first_n = steps[0]
        self.assertLess(first_t / first_n, 3.0, "\n".join(logs))       # text fields + a radio
        self.assertLess(res.timings["exec"] / 10, 4.0, "\n".join(logs))  # whole form incl. a 20-item select

    def test_ledger_and_page_lines_in_prompt(self):
        sim, grok, res, logs = run_sim()
        later = "\n".join(grok.calls[1:])
        self.assertIn("done, value checked", later)
        self.assertIn("PAGE:", grok.calls[0])
        self.assertIn("password: left for the user", later)


class LateAsk(SmartGrok):
    """Leaves お名前 for later and asks for it by its old id once the page has scrolled on."""

    def __init__(self):
        vals = dict(PROFILE)
        self.name_value = vals.pop("お名前")
        super().__init__(values=vals)
        self.name_id = None

    def ask(self, prompt, **kw):
        if self.name_id is None:
            self.name_id = int(re.search(r'\[(\d+)\] field "お名前" ', prompt).group(1))
        reply = json.loads(super().ask(prompt, **kw))
        if len(self.calls) == 2:
            acts = reply.get("actions", [reply])
            acts = [a for a in acts if a.get("type") != "done"]
            acts.insert(0, {"type": "fill", "id": self.name_id, "text": self.name_value})
            reply = {"actions": acts}
        return json.dumps(reply, ensure_ascii=False)


class OffscreenIds(unittest.TestCase):
    def test_field_scrolled_away_is_scrolled_back_to(self):
        g = LateAsk()
        sim, grok, res, logs = run_sim(grok=g)
        self.assertIn(f'[{g.name_id}] field "お名前"', grok.calls[1])     # SEEN EARLIER, same id
        self.assertTrue(any("scrolling up to" in l for l in logs), "\n".join(logs))
        self.assertEqual(sim.values.get("name"), "山田 太郎")
        self.assertEqual(sim.values.get("street"), "千代田1-1")


class Focus(unittest.TestCase):
    def test_focus_slower_than_the_timeout(self):
        sim, _, _, logs = run_sim(brave_sim.BraveSim(focus_delay=1.8))
        for rid, want in [("name", "山田 太郎"), ("kana", "ヤマダ タロウ"), ("tel", "09000000001")]:
            self.assertEqual(sim.values.get(rid), want, "\n".join(logs))

    def test_paste_waits_for_focus(self):
        sim = brave_sim.BraveSim(focus_delay=1.0)
        sim, _, _, logs = run_sim(sim)
        self.assertEqual(sim.values.get("email2"), "taro@example.com")

    def test_ignored_tap_is_repeated(self):
        sim, _, _, logs = run_sim(brave_sim.BraveSim(deaf_taps=1))
        self.assertEqual(sim.values.get("name"), "山田 太郎")
        self.assertTrue(any("did not take focus; tapping again" in l for l in logs))

    def test_select_all_used_on_android13(self):
        sim, _, _, _ = run_sim(brave_sim.BraveSim(values={"name": "old"}))
        self.assertEqual(sim.values["name"], "山田 太郎")
        self.assertTrue(any("input keycombination 113 29" in c for c in sim.cmds))

    def test_older_android_clears_with_delete_keys(self):
        sim, _, _, _ = run_sim(brave_sim.BraveSim(sdk=30, values={"name": "old"}))
        self.assertEqual(sim.values["name"], "山田 太郎")
        self.assertFalse(any("keycombination" in c for c in sim.cmds))


class ImeSafety(unittest.TestCase):
    def test_ascii_goes_through_the_clipboard(self):
        class Sh:
            cmds = []

            def run(self, c):
                self.cmds.append(c)
                return ""
        clip = []
        ex = agent.RishExecutor(Sh(), clipboard_set=clip.append)
        ex.type_text("taro@example.com")
        self.assertEqual(clip, ["taro@example.com"])
        self.assertEqual(Sh.cmds, ["input keyevent 279"])

    def test_without_termux_api_ascii_falls_back_with_a_warning(self):
        class Sh:
            cmds = []

            def run(self, c):
                self.cmds.append(c)
                return ""

        def missing(t):
            raise agent.ExecutorError("no termux-clipboard-set")
        ex = agent.RishExecutor(Sh(), clipboard_set=missing)
        ex.type_text("abc")
        self.assertTrue(Sh.cmds[0].startswith("input text"))
        self.assertIn("Termux:API", ex.take_note())
        with self.assertRaises(agent.ExecutorError):
            ex.type_text("山田")

    def test_mangling_model(self):
        self.assertNotEqual(brave_sim.mangle("taro@example.com"), "taro@example.com")


class StableIds(unittest.TestCase):
    def test_registry_keeps_ids_across_scrolled_dumps(self):
        reg = Registry()
        t1 = uitree.build_tree(uisim.brave_form(), 1080, 2400)
        reg.assign(t1)
        ids1 = {e.rid: e.id for e in t1.elements if e.rid}
        t2 = uitree.build_tree(uisim.brave_form(shift=700, web_bottom=1330), 1080, 2400)
        new = reg.assign(t2, expected_delta=700)
        ids2 = {e.rid: e.id for e in t2.elements if e.rid}
        for rid in ("email", "email_confirm", "password", "tel"):
            self.assertEqual(ids1[rid], ids2[rid], rid)
        self.assertEqual(new, [])
        self.assertAlmostEqual(reg.offset, 700, delta=5)

    def test_same_label_elements_are_told_apart_by_position(self):
        sim = brave_sim.BraveSim()
        reg = Registry()
        t1 = uitree.build_tree(sim.xml(), 1080, 2400)
        reg.assign(t1)
        sim.scroll_by(600)
        t2 = uitree.build_tree(sim.xml(), 1080, 2400)
        reg.assign(t2, expected_delta=600)
        a = {e.label: e.id for e in t1.elements}
        b = {e.label: e.id for e in t2.elements}
        for label in set(a) & set(b):
            self.assertEqual(a[label], b[label], label)

    def test_token_parsing(self):
        self.assertEqual(agent._parse_input_token("  StartInput #12:\n  StartInput #13:\n"), "13")
        self.assertIsNone(agent._parse_input_token(""))


class Selects(unittest.TestCase):
    def test_spinner_is_a_select(self):
        sim = brave_sim.BraveSim()
        sim.scroll_by(2000)
        t = uitree.build_tree(sim.xml(), 1080, 2400)
        sel = [e for e in t.elements if e.kind == "select"]
        self.assertEqual([e.label for e in sel], ["都道府県"])
        self.assertEqual(sel[0].value, "選択してください")

    def test_select_action_parses(self):
        a = agent.parse_actions(json.dumps({"type": "select", "id": 4, "option": "東京都"}), 10, 10, ids={4})[0]
        self.assertEqual((a.kind, a.id, a.text), ("select", 4, "東京都"))
        with self.assertRaises(agent.ActionError):
            agent.parse_actions(json.dumps({"type": "select", "x": 1, "y": 1, "option": "x"}), 10, 10, ids={4})


if __name__ == "__main__":
    unittest.main()
