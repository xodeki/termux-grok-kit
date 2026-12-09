"""v0.1.7: labels from the screen layout, fixed headers, address split, safer dropdowns.

The shop layout in brave_sim and the fixtures are synthetic: modelled on a phone recording of a
member-registration form (labels above the boxes, a fixed "ショップへ戻る" header link,
都道府県 dropdown, postal-code autofill), not a dump taken from that phone.
"""
import json
import os
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

import brave_sim  # noqa: E402
from test_v015 import LINE_RE, prep  # noqa: E402
from termux_grok import agent, profiles, uitree  # noqa: E402
from termux_grok.filler import Registry  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
PROFILE_TEXT = ("名前: 山田 太郎\nフリガナ: ヤマダ タロウ\nメール: taro@example.com\n電話: 09000000001\n"
                "郵便番号: 1000001\n住所: 東京都千代田区千代田1-1")
VALUES = {"お名前": "山田 太郎", "お名前（フリガナ）": "ヤマダ タロウ", "メールアドレス": "taro@example.com",
          "メールアドレス確認": "taro@example.com", "電話番号": "09000000001", "郵便番号": "1000001"}


class ShopGrok:
    """Scripted Grok: matches values by the labels in UI ELEMENTS and takes the address parts
    from the ADDRESS SPLIT block, like the real one is told to."""

    def __init__(self, header_fill=False):
        self.calls, self.header_fill = [], header_fill

    def ask(self, prompt, **kw):
        self.calls.append(prompt)
        split = {}
        if "ADDRESS SPLIT" in prompt:
            for ln in prompt.split("ADDRESS SPLIT", 1)[1].split("\n\n", 1)[0].splitlines()[1:]:
                k, _, v = ln.partition(": ")
                split[k.split(" ")[0]] = v
        values = dict(VALUES, 市区町村=split.get("市区町村", ""), それ以降の住所=split.get("それ以降の住所", ""))
        acts = []
        block = prompt.split("UI ELEMENTS (from", 1)[1].split("\n\n", 1)[0] if "UI ELEMENTS (from" in prompt else ""
        for ln in block.splitlines()[1:]:
            m = LINE_RE.match(ln.strip())
            if not m:
                continue
            sid, kind, label, rest = int(m.group(1)), m.group(2), m.group(3), m.group(4)
            if "[done" in rest or "left for the user" in rest:
                continue
            if self.header_fill and label == "ショップへ戻る" and len(self.calls) == 2:
                acts.append({"type": "fill", "id": sid, "text": "千代田1-1"})   # a confused reply
            if kind == "field":
                if "PASSWORD" in rest:
                    acts.append({"type": "fill", "id": sid, "secret": "password", "label": label})
                elif values.get(label) and f'value="{values[label]}"' not in rest:
                    acts.append({"type": "fill", "id": sid, "text": values[label], "label": label})
            elif kind == "select" and label == "都道府県" and split.get("都道府県") \
                    and split["都道府県"] not in rest:
                acts.append({"type": "select", "id": sid, "option": split["都道府県"]})
            elif kind == "radio" and label == "希望しません。" and "unchecked" in rest:
                acts.append({"type": "tap", "id": sid, "label": label})
        if not acts:
            if "end of the page has been reached" in prompt:
                return json.dumps({"type": "done", "success": True, "message": "all fields filled"})
            return json.dumps({"actions": [{"type": "wait", "seconds": 0}]})
        return json.dumps({"actions": acts[:12]}, ensure_ascii=False)


def run_shop(sim=None, grok=None, **kw):
    sim = sim or brave_sim.BraveSim(layout="shop", label_after=True, popup=True, rids=False)
    grok = grok or ShopGrok()
    ex = agent.RishExecutor(sim, clipboard_set=sim.set_clipboard)
    logs = []
    with patch("termux_grok.shizuku.read_local_copy", return_value=sim.raw_frame()):
        res = agent.run_agent("会員登録フォームを入力して。送信は押さない", client=grok, observe=ex.observe,
                              dump_ui=ex.dump_ui, executor=ex, prepare=prep, sleep=sim.sleep, clock=sim.clock,
                              log=logs.append, confirm=lambda q: False, max_batch=12, profile=PROFILE_TEXT, **kw)
    return sim, grok, res, logs


def labels(xml):
    t = uitree.build_tree(xml, 1080, 2400)
    return t, [(e.kind, e.label) for e in t.elements]


class ShopLabels(unittest.TestCase):
    """Bug 1 / 2: labels after their <input> in the document shifted every value by one field."""

    def test_fixture_labels_come_from_the_text_above_each_box(self):
        with open(os.path.join(FIX, "ui_shop_register.xml"), encoding="utf-8") as f:
            t, got = labels(f.read())
        fields = [lab for k, lab in got if k in ("field", "select")]
        self.assertEqual(fields[:4], ["お名前", "お名前（フリガナ）", "メールアドレス", "メールアドレス確認"])
        self.assertIn(("button", "ショップへ戻る"), got)
        self.assertFalse(any("ショップへ戻る" in lab for k, lab in got if k in ("field", "select")))
        self.assertTrue(all(e.required for e in t.elements if e.kind == "field"))

    def test_fixture_lower_part_labels(self):
        with open(os.path.join(FIX, "ui_shop_register_lower.xml"), encoding="utf-8") as f:
            _, got = labels(f.read())
        fields = [(k, lab) for k, lab in got if k in ("field", "select")]
        self.assertEqual(fields[-5:], [("field", "電話番号"), ("field", "郵便番号"), ("select", "都道府県"),
                                       ("field", "市区町村"), ("field", "それ以降の住所")])
        # the top box whose label scrolled away under the header: placeholder or nothing, never the header
        self.assertFalse(any("ショップへ戻る" in lab for _, lab in fields))

    def test_same_labels_whatever_the_document_order(self):
        for after in (False, True):
            for scroll in (0, 900, 1800, 2400):
                sim = brave_sim.BraveSim(layout="shop", label_after=after, rids=False)
                sim.scroll = scroll
                _, got = labels(sim.xml())
                for k, lab in got:
                    if k in ("field", "select"):
                        self.assertNotIn("ショップへ戻る", lab)
                        self.assertNotIn("入力必須", lab)
                        self.assertNotIn("希望", lab)

    def test_header_over_a_box_whose_label_is_gone(self):
        # the exact shape of bug 4: a box right under the fixed header, its label scrolled away
        with open(os.path.join(FIX, "ui_shop_header_overlap.xml"), encoding="utf-8") as f:
            _, got = labels(f.read())
        self.assertEqual(got[0], ("button", "ショップへ戻る"))
        self.assertEqual(got[1], ("field", "例）1000001"))
        self.assertEqual(got[2], ("select", "都道府県"))


class ShopEndToEnd(unittest.TestCase):
    def check_values(self, sim, logs):
        v = sim.values
        for rid, want in [("name", "山田 太郎"), ("kana", "ヤマダ タロウ"), ("email", "taro@example.com"),
                          ("email2", "taro@example.com"), ("tel", "09000000001"), ("zip", "1000001"),
                          ("pref", "東京都"), ("city", "千代田区"), ("addr", "千代田1-1")]:
            self.assertEqual(v.get(rid), want, f"{rid}: {v.get(rid)!r}\n" + "\n".join(logs))

    def test_every_value_lands_in_its_own_field(self):
        sim, grok, res, logs = run_shop()
        self.check_values(sim, logs)
        self.assertNotIn("pw", sim.values)
        self.assertEqual(res.status, "done", "\n".join(logs))
        self.assertFalse(sim.submitted)

    def test_never_scrolls_to_the_fixed_header(self):
        sim, grok, res, logs = run_shop()
        self.assertFalse(any("to #" in l and "ショップへ戻る" in l for l in logs), "\n".join(logs))
        self.assertEqual(sim.header_taps, 0)

    def test_a_fill_aimed_at_the_header_is_refused_and_the_rest_goes_on(self):
        sim, grok, res, logs = run_shop(grok=ShopGrok(header_fill=True))
        text = "\n".join(logs)
        self.assertIn("not using it for fill", text)
        self.assertFalse(any("scrolling" in l and "ショップへ戻る" in l for l in logs), text)
        self.check_values(sim, logs)

    def test_ids_stay_the_same_while_scrolling(self):
        sim, grok, res, logs = run_shop()
        ids = {}
        for p in grok.calls:
            for ln in p.splitlines():
                m = LINE_RE.match(ln.strip())
                if m and m.group(2) in ("field", "select") and not m.group(3).startswith("例"):
                    ids.setdefault(m.group(3), set()).add(int(m.group(1)))
        for lab, s in ids.items():
            self.assertEqual(len(s), 1, f"{lab}: {s}")

    def test_prompt_has_the_address_split(self):
        _, grok, _, _ = run_shop()
        self.assertIn("都道府県 (prefecture): 東京都", grok.calls[0])
        self.assertIn("市区町村 (city): 千代田区", grok.calls[0])
        self.assertIn("それ以降の住所 (rest of the address): 千代田1-1", grok.calls[0])

    def test_with_ids_and_labels_in_document_order_too(self):
        sim, grok, res, logs = run_shop(brave_sim.BraveSim(layout="shop"))
        self.check_values(sim, logs)

    def test_simeji_slow_focus(self):
        sim, grok, res, logs = run_shop(brave_sim.BraveSim(layout="shop", label_after=True, popup=True,
                                                           rids=False, focus_delay=0.9))
        self.check_values(sim, logs)


class StickyRegistry(unittest.TestCase):
    def test_fixed_header_is_marked_sticky(self):
        sim = brave_sim.BraveSim(layout="shop", label_after=True, rids=False)
        reg = Registry()
        t0 = uitree.build_tree(sim.xml(), 1080, 2400)
        reg.assign(t0)
        hid = [e.id for e in t0.elements if e.label == "ショップへ戻る"][0]
        for dy in (600, 1300, 300):
            sim.scroll += dy
            t = uitree.build_tree(sim.xml(), 1080, 2400)
            reg.assign(t, expected_delta=dy)
            self.assertEqual([e.id for e in t.elements if e.label == "ショップへ戻る"], [hid])
        self.assertTrue(reg.get(hid).sticky)
        fields = [en for en in reg.entries.values() if en.kind in ("field", "select")]
        self.assertFalse(any(en.sticky for en in fields))

    def test_label_cut_off_keeps_the_id(self):
        sim = brave_sim.BraveSim(layout="shop", label_after=True, rids=False)
        reg = Registry()
        zip_item = [it for it in sim.items if it.get("rid") == "zip"][0]
        sim.scroll = zip_item["y"] - 600
        t = uitree.build_tree(sim.xml(), 1080, 2400)
        reg.assign(t)
        zid = [e.id for e in t.elements if e.label == "郵便番号"][0]
        # scroll so the label is above the page view but the box is still visible
        dy = (zip_item["y"] + 30) - sim.scroll
        sim.scroll += dy
        t = uitree.build_tree(sim.xml(), 1080, 2400)
        reg.assign(t, expected_delta=dy)
        top = min((e for e in t.elements if e.kind == "field"), key=lambda e: e.bounds[1])
        self.assertEqual(top.id, zid)
        self.assertEqual(top.label, "郵便番号")


class AddressSplit(unittest.TestCase):
    def test_parts(self):
        cases = {"東京都千代田区千代田1-1": ("東京都", "千代田区", "千代田1-1"),
                 "北海道北見市北5条1-1": ("北海道", "北見市", "北5条1-1"),
                 "大阪府大阪市北区梅田1-1": ("大阪府", "大阪市北区", "梅田1-1"),
                 "神奈川県横浜市中区本町1": ("神奈川県", "横浜市中区", "本町1"),
                 "長野県北佐久郡軽井沢町1": ("長野県", "北佐久郡軽井沢町", "1"),
                 "和歌山県和歌山市1": ("和歌山県", "和歌山市", "1"),
                 "〒100-0001 東京都千代田区千代田1-1": ("東京都", "千代田区", "千代田1-1"),
                 "東京都府中市宮西町1": ("東京都", "府中市", "宮西町1")}
        for a, want in cases.items():
            self.assertEqual(profiles.address_parts(a), want, a)
        self.assertIsNone(profiles.address_parts("1 Main St"))

    def test_lines_only_when_the_profile_has_no_parts(self):
        self.assertIn("市区町村 (city): 千代田区", profiles.address_lines(PROFILE_TEXT))
        self.assertIsNone(profiles.address_lines(PROFILE_TEXT + "\n都道府県: 東京都"))
        self.assertIsNone(profiles.address_lines("名前: 山田"))


class SafeSelect(unittest.TestCase):
    def _session(self, sim):
        ex = agent.RishExecutor(sim, clipboard_set=sim.set_clipboard)
        from termux_grok.filler import TreeSession
        reg = Registry()
        pref = [it for it in sim.items if it.get("rid") == "pref"][0]
        sim.scroll = pref["y"] - 700
        tree = uitree.build_tree(sim.xml(), 1080, 2400)
        reg.assign(tree)
        logs = []
        s = TreeSession(tree=tree, registry=reg, executor=ex, dump=ex.dump_ui, sleep=sim.sleep,
                        clock=sim.clock, log=logs.append)
        sid = [e.id for e in tree.elements if e.kind == "select"][0]
        return s, sid, logs

    def test_option_far_down_the_list(self):
        sim = brave_sim.BraveSim(layout="shop", rids=False)
        s, sid, _ = self._session(sim)
        r = s.select(sid, "沖縄県")
        s.flush()
        self.assertEqual(sim.values.get("pref"), "沖縄県")
        self.assertTrue(s.results[sid].ok)

    def test_option_above_the_current_value(self):
        sim = brave_sim.BraveSim(layout="shop", rids=False, values={"pref": "沖縄県"})
        s, sid, _ = self._session(sim)
        s.select(sid, "東京都")
        s.flush()
        self.assertEqual(sim.values.get("pref"), "東京都")

    def test_missing_option_never_picks_the_first_row(self):
        sim = brave_sim.BraveSim(layout="shop", rids=False)
        s, sid, _ = self._session(sim)
        r = s.select(sid, "東京")    # partial matches only when exactly one row fits
        s.flush()
        self.assertEqual(sim.values.get("pref"), "東京都")
        sim2 = brave_sim.BraveSim(layout="shop", rids=False)
        s2, sid2, _ = self._session(sim2)
        r2 = s2.select(sid2, "Atlantis")
        self.assertEqual(r2.status, "failed")
        self.assertNotIn("pref", sim2.values)

    def test_header_text_in_the_page_is_not_an_option(self):
        sim = brave_sim.BraveSim(layout="shop", rids=False)
        s, sid, _ = self._session(sim)
        sim.popup_disabled = True
        r = s.select(sid, "東京都")
        self.assertEqual(r.status, "failed")
        self.assertIn("did not open", r.note)


class OldShiftReproduced(unittest.TestCase):
    """Backs the root-cause statement: the v0.1.6 rule (text between the previous input and this
    one in document order) on the same layout gives the shifted labels seen on the phone."""

    def test_document_order_rule_shifts_labels(self):
        sim = brave_sim.BraveSim(layout="shop", label_after=True, rids=False)
        nodes = uitree.parse_dump(sim.xml())
        flat = [n for n in nodes if n.in_webview]
        inputs = [n for n in flat if "EditText" in n.cls or "Spinner" in n.cls]
        old = []
        prev = -1
        for f in inputs:
            between = [n.text for n in flat if prev < n.order < f.order and n.text and "EditText" not in n.cls
                       and n.text != "*" and n.text != "ショップへ戻る"]
            old.append(between[-1] if between else "")
            prev = f.order
        self.assertEqual(old[1], "お名前")             # the フリガナ box gets the お名前 label
        self.assertEqual(old[2], "お名前（フリガナ）")
        self.assertNotEqual(old[0], "お名前")
