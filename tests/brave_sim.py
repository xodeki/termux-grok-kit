"""A shell-level simulator of Brave on Android for the REAL RishExecutor.

It answers the commands RishExecutor sends through rish (`input tap`, `input
keyevent`, `input keycombination`, `input motionevent`, `input text`,
`dumpsys input_method`, `uiautomator dump ... ; cat ...`, `screencap ...`) and
models what broke on the phone with v0.1.4:

* focus moves only `focus_delay` seconds after a tap (text inserted earlier
  lands in the previously focused field),
* `input text` goes through a Japanese keyboard and comes out mangled,
* only on-screen elements are in the UI dump (like Brave), the page scrolls, and
  the keyboard shrinks the WebView,
* a <select> opens a popup list that has to be scrolled.

Time is simulated: every shell command costs `cmd_cost` seconds, sleeps advance
the clock, `uiautomator dump` costs `dump_cost`.
"""
from __future__ import annotations

import re
import struct

from uisim import doc, node

W, H = 1080, 2400
WEB_TOP = 212
WEB_BOTTOM = 2160
WEB_BOTTOM_KB = 1330
PREFS = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県",
         "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県"]


def mangle(text: str) -> str:
    """What a kana-mode Japanese keyboard makes of ASCII typed key by key."""
    table = {"ta": "た", "ro": "ろ", "e": "え", "a": "あ", "ma": "ま", "pe": "ぺ", "ko": "こ", "@": "＠", ".": "。"}
    out, i = "", 0
    while i < len(text):
        for n in (2, 1):
            if text[i:i + n] in table:
                out += table[text[i:i + n]]
                i += n
                break
        else:
            out += chr(ord(text[i]) + 0xFEE0) if "!" <= text[i] <= "~" else text[i]
            i += 1
    return out


def long_form():
    """Items in page coordinates (y from the top of the page)."""
    items, y = [], 40
    items.append(dict(kind="heading", text="会員情報登録", y=y, h=80))
    y += 140
    for label, rid, pw in [("お名前", "name", False), ("お名前（フリガナ）", "kana", False),
                           ("メールアドレス", "email", False), ("メールアドレス確認", "email2", False),
                           ("パスワード", "pw", True), ("パスワード確認", "pw2", True)]:
        items.append(dict(kind="field", label=label, rid=rid, password=pw, y=y, h=190))
        y += 260
    items.append(dict(kind="radios", label="メールマガジン", rid="mag", options=["希望します", "希望しません"], y=y, h=150))
    y += 220
    for label, rid in [("電話番号", "tel"), ("郵便番号", "zip")]:
        items.append(dict(kind="field", label=label, rid=rid, password=False, y=y, h=190))
        y += 260
    items.append(dict(kind="select", label="都道府県", rid="pref", y=y, h=190))
    y += 260
    for label, rid in [("市区町村", "city"), ("番地・建物名", "street")]:
        items.append(dict(kind="field", label=label, rid=rid, password=False, y=y, h=190))
        y += 260
    items.append(dict(kind="check", label="利用規約に同意する", rid="agree", y=y, h=90))
    y += 160
    items.append(dict(kind="button", text="この内容で会員登録する", rid="submit", y=y, h=130))
    y += 400
    return items, y


class BraveSim:
    def __init__(self, focus_delay=0.5, deaf_taps=0, sdk=34, cmd_cost=0.12, dump_cost=2.2,
                 values=None, wrong_focus_once=False):
        self.items, self.page_h = long_form()
        self.values = dict(values or {})
        self.radio = {}            # rid -> chosen option
        self.checked = set()
        self.focused = None
        self.pending_focus = None  # (due_time, rid)
        self.token = 7
        self.kb = False
        self.scroll = 0
        self.now = 0.0
        self.focus_delay = focus_delay
        self.deaf_taps = deaf_taps
        self.sdk = sdk
        self.cmd_cost, self.dump_cost = cmd_cost, dump_cost
        self.clipboard = ""
        self.select_all = False
        self.popup = None          # (rid, first visible index)
        self.cmds = []
        self.typed_raw = []        # `input text` payloads (must stay empty)
        self.submitted = False
        self.dumps = 0
        self.touch = None

    # ---- clock ----------------------------------------------------------------
    def sleep(self, s):
        self.now += max(0.0, s)
        self._tick()

    def clock(self):
        return self.now

    def _tick(self):
        if self.pending_focus and self.now >= self.pending_focus[0]:
            rid = self.pending_focus[1]
            self.pending_focus = None
            if rid != self.focused:
                self.focused = rid
                self.token += 1
                self.select_all = False
            self.kb = True
            self._reveal_focused()

    # ---- geometry ---------------------------------------------------------------
    def web_bottom(self):
        return WEB_BOTTOM_KB if self.kb else WEB_BOTTOM

    def max_scroll(self):
        return max(0, self.page_h - (self.web_bottom() - WEB_TOP))

    def to_screen(self, py):
        return py - self.scroll + WEB_TOP

    def _reveal_focused(self):
        it = self._item(self.focused)
        if it is None:
            return
        bottom = self.to_screen(it["y"] + it["h"])
        if bottom > self.web_bottom():
            self.scroll = min(self.max_scroll(), self.scroll + bottom - self.web_bottom() + 40)

    def _item(self, rid):
        for it in self.items:
            if it.get("rid") == rid:
                return it
        return None

    def input_box(self, it):
        top = self.to_screen(it["y"] + 70)
        return (40, top, 1040, top + 110)

    def radio_boxes(self, it):
        top = self.to_screen(it["y"] + 70)
        return [(40 + k * 500, top, 120 + k * 500, top + 80) for k in range(len(it["options"]))]

    def visible(self, top, bottom):
        return bottom > WEB_TOP and top < self.web_bottom()

    # ---- the UI dump --------------------------------------------------------------
    def xml(self):
        self.dumps += 1
        if self.popup is not None:
            return self._popup_xml()
        kids = []
        for it in self.items:
            top = self.to_screen(it["y"])
            if not self.visible(top, top + it["h"]):
                continue   # Brave only exposes what is on screen
            k = it["kind"]
            if k == "heading":
                kids.append(node("android.widget.TextView", (40, top, 1040, top + 80), text=it["text"]))
            elif k in ("field", "select"):
                kids.append(node("android.widget.TextView", (40, top, 600, top + 50), text=it["label"], clickable=True))
                kids.append(node("android.widget.TextView", (610, top + 5, 680, top + 45), text="*"))
                b = self.input_box(it)
                if k == "field":
                    v = self.values.get(it["rid"], "")
                    if it["password"] and v:
                        v = "•" * len(v)
                    kids.append(node("android.widget.EditText", b, text=v, rid=it["rid"], clickable=True,
                                     focusable=True, focused=self.focused == it["rid"], password=it["password"]))
                else:
                    v = self.values.get(it["rid"], "選択してください")
                    kids.append(node("android.widget.Spinner", b, text=v, rid=it["rid"], clickable=True, focusable=True))
            elif k == "radios":
                kids.append(node("android.widget.TextView", (40, top, 600, top + 50), text=it["label"]))
                for opt, b in zip(it["options"], self.radio_boxes(it)):
                    kids.append(node("android.widget.RadioButton", b, checkable=True, clickable=True, focusable=True,
                                     checked=self.radio.get(it["rid"]) == opt))
                    kids.append(node("android.widget.TextView", (b[2] + 10, b[1] + 10, b[2] + 380, b[3] - 10), text=opt))
            elif k == "check":
                b = (40, top, 120, top + 80)
                kids.append(node("android.widget.CheckBox", b, checkable=True, clickable=True, focusable=True,
                                 checked=it["rid"] in self.checked))
                kids.append(node("android.widget.TextView", (130, top + 10, 900, top + 70), text=it["label"]))
            elif k == "button":
                kids.append(node("android.widget.Button", (240, top, 840, top + 130), text=it["text"], clickable=True,
                                 focusable=True))
        wb = self.web_bottom()
        page = node("android.view.View", (0, WEB_TOP, W, wb), children=kids or (node("android.view.View", (0, WEB_TOP, W, wb)),))
        web = node("android.webkit.WebView", (0, WEB_TOP, W, wb), text="会員情報登録", scrollable=True, focusable=True,
                   children=(page,))
        toolbar = node("android.widget.FrameLayout", (0, 63, W, WEB_TOP), rid="com.brave.browser:id/control_container",
                       children=(node("android.widget.EditText", (140, 90, 900, 190), text="https://example.com/entry",
                                      rid="com.brave.browser:id/url_bar", clickable=True, focusable=True),))
        root = node("android.widget.FrameLayout", (0, 0, W, H), children=(
            node("android.widget.LinearLayout", (0, 63, W, H), children=(toolbar, web)),))
        return doc(root)

    def _popup_xml(self):
        rid, first = self.popup
        opts = []
        for k, name in enumerate(PREFS[first:first + 8]):
            top = 700 + k * 120
            opts.append(node("android.widget.CheckedTextView", (100, top, 980, top + 120), text=name, clickable=True,
                             checkable=True, checked=self.values.get(rid) == name))
        lst = node("android.widget.ListView", (100, 700, 980, 1660), scrollable=True, children=tuple(opts))
        return doc(node("android.widget.FrameLayout", (0, 0, W, H), children=(lst,)))

    # ---- input ------------------------------------------------------------------------
    def tap(self, x, y):
        if self.popup is not None:
            rid, first = self.popup
            k = (y - 700) // 120
            if 100 <= x < 980 and 700 <= y < 1660 and 0 <= first + k < len(PREFS):
                self.values[rid] = PREFS[first + k]
            self.popup = None
            return
        if not (WEB_TOP <= y < self.web_bottom()):
            return
        for it in self.items:
            if it["kind"] in ("field", "select"):
                b = self.input_box(it)
                if b[0] <= x < b[2] and b[1] <= y < b[3]:
                    if it["kind"] == "select":
                        cur = self.values.get(it["rid"])
                        self.popup = (it["rid"], max(0, PREFS.index(cur) - 2) if cur in PREFS else 0)
                        return
                    if self.deaf_taps > 0:
                        self.deaf_taps -= 1
                        return
                    self.pending_focus = (self.now + self.focus_delay, it["rid"])
                    return
            elif it["kind"] == "radios":
                for opt, b in zip(it["options"], self.radio_boxes(it)):
                    if b[0] <= x < b[2] and b[1] <= y < b[3]:
                        self.radio[it["rid"]] = opt
                        return
            elif it["kind"] == "check":
                top = self.to_screen(it["y"])
                if 40 <= x < 120 and top <= y < top + 80:
                    self.checked ^= {it["rid"]}
                    return
            elif it["kind"] == "button":
                top = self.to_screen(it["y"])
                if 240 <= x < 840 and top <= y < top + 130:
                    self.submitted = True
                    return

    def _insert(self, text):
        if not self.focused:
            return
        cur = "" if self.select_all else self.values.get(self.focused, "")
        self.values[self.focused] = cur + text
        self.select_all = False

    def key(self, code):
        if code == 4:
            if self.popup is not None:
                self.popup = None
            elif self.kb:
                self.kb = False
                self.scroll = min(self.scroll, self.max_scroll())
        elif code == 279:
            self._insert(self.clipboard)
        elif code == 67:
            if self.focused:
                self.values[self.focused] = "" if self.select_all else self.values.get(self.focused, "")[:-1]
            self.select_all = False
        elif code == 123:
            self.select_all = False

    def scroll_by(self, dy):
        if self.popup is not None:
            rid, first = self.popup
            self.popup = (rid, max(0, min(len(PREFS) - 8, first + (4 if dy > 0 else -4))))
            return
        self.scroll = max(0, min(self.max_scroll(), self.scroll + dy))

    # ---- the shell -----------------------------------------------------------------------
    def run(self, cmd):
        self.cmds.append(cmd)
        self.now += self.cmd_cost
        self._tick()
        out = []
        if "uiautomator dump" in cmd:
            self.now += self.dump_cost
            self._tick()
        for part in re.split(r";|&&", cmd):
            p = part.strip()
            if p.startswith("dumpsys input_method"):
                if "StartInput" in p:
                    out.append(f"  StartInput #{self.token}:\n")
                else:
                    out.append(f"  mInputShown={'true' if self.kb else 'false'}\n")
            elif p.startswith("getprop ro.build.version.sdk"):
                out.append(f"{self.sdk}\n")
            elif p.startswith("input tap"):
                _, _, x, y = p.split()[:4]
                self.tap(int(x), int(y))
            elif p.startswith("input keyevent"):
                for c in p.split()[2:]:
                    if c.isdigit():
                        self.key(int(c))
            elif p.startswith("input keycombination"):
                codes = p.split()[2:]
                if codes == ["113", "29"]:
                    self.select_all = True
            elif p.startswith("input text"):
                payload = p[len("input text"):].strip().strip("'").replace("%s", " ")
                self.typed_raw.append(payload)
                self._insert(mangle(payload))
            elif p.startswith("input motionevent"):
                a = p.split()
                act, y = a[2], int(a[4])
                if act == "DOWN":
                    self.touch = y
                elif act == "UP" and self.touch is not None:
                    self.scroll_by(self.touch - y)
                    self.touch = None
            elif p.startswith("input swipe"):
                a = [int(v) for v in p.split()[2:6]]
                self.scroll_by(a[1] - a[3])
            elif p.startswith("sleep"):
                self.now += float(p.split()[1])
                self._tick()
            elif p.startswith("cat ") and "termux_grok_ui.xml" in p:
                out.append(self.xml() + "\n")
            elif p.startswith("echo __SCAP__"):
                out.append("__SCAP__0\n")
        return "".join(out)

    def raw_frame(self):
        return struct.pack("<IIII", W, H, 1, 0) + b"\xee\xee\xee\xff" * (W * H)

    # ---- helpers for tests ------------------------------------------------------------------
    def set_clipboard(self, text):
        self.now += 0.3
        self.clipboard = text


def screen_text(prompt):
    return prompt
