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
PREFS47 = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県",
           "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県",
           "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県",
           "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県",
           "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"]
# what the shop page's postal-code lookup fills in (like ajaxzip3)
ZIP_LOOKUP = {"0900000": ("北海道", "北見市"), "1000001": ("東京都", "千代田区")}
HEADER = (790, WEB_TOP + 10, 1060, WEB_TOP + 90)   # fixed "ショップへ戻る" link, top right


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


def shop_form():
    """The layout from the v0.1.6 phone run: a fixed header link, then the form (labels above the boxes)."""
    items, y = [], 120
    items.append(dict(kind="heading", text="会員情報登録", y=y, h=80))
    y += 100
    items.append(dict(kind="heading", text="以下のフォームに必要事項をご入力ください。", y=y, h=60))
    y += 70
    items.append(dict(kind="heading", text="＊は入力必須項目です", y=y, h=60))
    y += 110
    for label, rid, pw, ph in [("お名前", "name", False, "例）山田太郎"), ("お名前（フリガナ）", "kana", False, "例）ヤマダタロウ"),
                               ("メールアドレス", "email", False, "例）info@example.com"),
                               ("メールアドレス確認", "email2", False, ""),
                               ("パスワード", "pw", True, ""), ("パスワード確認", "pw2", True, "")]:
        items.append(dict(kind="field", label=label, rid=rid, password=pw, y=y, h=190, ph=ph))
        y += 260
    items.append(dict(kind="radios", label="メールマガジン", rid="mag", options=["希望します。", "希望しません。"], y=y, h=150))
    y += 220
    for label, rid, ph in [("電話番号", "tel", "例）09012345678"), ("郵便番号", "zip", "例）1000001")]:
        items.append(dict(kind="field", label=label, rid=rid, password=False, y=y, h=190, ph=ph))
        y += 260
    items.append(dict(kind="select", label="都道府県", rid="pref", y=y, h=190))
    y += 260
    for label, rid, ph in [("市区町村", "city", "例）港区"), ("それ以降の住所", "addr", "例）1-2-3")]:
        items.append(dict(kind="field", label=label, rid=rid, password=False, y=y, h=190, ph=ph))
        y += 260
    items.append(dict(kind="heading", text="会員規約について", y=y, h=80))
    y += 900
    return items, y


class BraveSim:
    def __init__(self, focus_delay=0.5, deaf_taps=0, sdk=34, cmd_cost=0.12, dump_cost=2.2,
                 values=None, wrong_focus_once=False, layout="long", label_after=False, popup=False,
                 rids=True, ctrla_noop=False, stubborn=False, never_clear=False, steal_first=(),
                 city_autofill=None):
        self.shop = layout == "shop"
        self.items, self.page_h = shop_form() if self.shop else long_form()
        self.prefs = PREFS47 if self.shop else PREFS
        self.label_after = label_after     # <label> after its <input> in the document (CSS puts it above)
        self.popup_overlay = popup         # an autofill popup sits on top of the keyboard and eats taps
        self.rids = rids                   # Chromium exposes the HTML id as resource-id (not always)
        self.header_taps = 0
        self.ctrla_noop = ctrla_noop       # Ctrl+A does nothing in this <input> (WebView)
        self.stubborn = stubborn           # DEL only works on a Shift+End selection
        self.never_clear = never_clear     # nothing can empty the field
        self.steal_first = set(steal_first)  # rids whose first paste is lost (an autofill popup is on top)
        self.stolen = []
        self.inserts = []                  # (rid, text) of every paste / input
        self.city_autofill = city_autofill  # text the page puts in 市区町村 after the postal code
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
    def _vis(self, b):
        return b[3] > WEB_TOP and b[1] < self.web_bottom()

    def xml(self):
        self.dumps += 1
        if self.popup is not None:
            return self._popup_xml()
        kids = []

        def add(n_b, mk):
            if self._vis(n_b):
                kids.append(mk())
        if self.shop:
            # position:fixed header: first in the document, always at the top of the page view
            kids.append(node("android.view.View", HEADER, text="ショップへ戻る", clickable=True, focusable=True,
                             children=(node("android.widget.TextView", HEADER, text="ショップへ戻る"),)))
        for it in self.items:
            top = self.to_screen(it["y"])
            k = it["kind"]
            rid = it.get("rid", "") if self.rids else ""
            if k == "heading":
                b = (40, top, 1040, top + it["h"])
                add(b, lambda b=b, it=it: node("android.widget.TextView", b, text=it["text"]))
            elif k in ("field", "select"):
                lb = (40, top, 600, top + 50)
                sb = (610, top + 5, 680, top + 45)
                label = [lambda lb=lb, it=it: node("android.widget.TextView", lb, text=it["label"], clickable=True),
                         lambda sb=sb: node("android.widget.TextView", sb, text="*")]
                b = self.input_box(it)
                if k == "field":
                    v = self.values.get(it["rid"], "")
                    if it["password"] and v:
                        v = "•" * len(v)
                    ph = it.get("ph") or None
                    box = lambda b=b, v=v, it=it, ph=ph, rid=rid: node(
                        "android.widget.EditText", b, text=v, rid=rid, clickable=True, focusable=True,
                        focused=self.focused == it["rid"], password=it["password"], hint=ph)
                else:
                    v = self.values.get(it["rid"], "選択してください")
                    box = lambda b=b, v=v, rid=rid: node("android.widget.Spinner", b, text=v, rid=rid,
                                                          clickable=True, focusable=True)
                parts = ([(b, box)] + [(lb, label[0]), (sb, label[1])]) if self.label_after \
                    else ([(lb, label[0]), (sb, label[1])] + [(b, box)])
                for bb, mk in parts:
                    add(bb, mk)
            elif k == "radios":
                lb = (40, top, 600, top + 50)
                add(lb, lambda lb=lb, it=it: node("android.widget.TextView", lb, text=it["label"]))
                for opt, b in zip(it["options"], self.radio_boxes(it)):
                    add(b, lambda b=b, opt=opt, it=it: node("android.widget.RadioButton", b, checkable=True,
                                                            clickable=True, focusable=True,
                                                            checked=self.radio.get(it["rid"]) == opt))
                    tb = (b[2] + 10, b[1] + 10, b[2] + 380, b[3] - 10)
                    add(tb, lambda tb=tb, opt=opt: node("android.widget.TextView", tb, text=opt))
            elif k == "check":
                b = (40, top, 120, top + 80)
                add(b, lambda b=b, it=it: node("android.widget.CheckBox", b, checkable=True, clickable=True,
                                               focusable=True, checked=it["rid"] in self.checked))
                tb = (130, top + 10, 900, top + 70)
                add(tb, lambda tb=tb, it=it: node("android.widget.TextView", tb, text=it["label"]))
            elif k == "button":
                b = (240, top, 840, top + 130)
                add(b, lambda b=b, it=it: node("android.widget.Button", b, text=it["text"], clickable=True,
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
        for k, name in enumerate(self.prefs[first:first + 8]):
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
            if 100 <= x < 980 and 700 <= y < 1660 and 0 <= first + k < len(self.prefs):
                self.values[rid] = self.prefs[first + k]
            self.popup = None
            return
        if not (WEB_TOP <= y < self.web_bottom()):
            return
        if self.shop and HEADER[0] <= x < HEADER[2] and HEADER[1] <= y < HEADER[3]:
            self.header_taps += 1          # the fixed header is on top of the page content
            return
        if self.popup_overlay and self.kb and self.web_bottom() - 150 <= y < self.web_bottom():
            self.popup_taps = getattr(self, "popup_taps", 0) + 1   # the autofill popup took the tap
            return
        for it in self.items:
            if it["kind"] in ("field", "select"):
                b = self.input_box(it)
                if b[0] <= x < b[2] and b[1] <= y < b[3]:
                    if it["kind"] == "select":
                        if getattr(self, "popup_disabled", False):
                            return
                        cur = self.values.get(it["rid"])
                        self.popup = (it["rid"], max(0, self.prefs.index(cur) - 2) if cur in self.prefs else 0)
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
        self.inserts.append((self.focused, text))
        if self.focused in self.steal_first:
            self.steal_first.discard(self.focused)
            self.stolen.append(self.focused)
            self.select_all = False
            return
        cur = "" if self.select_all else self.values.get(self.focused, "")
        val = cur + text
        if self.shop and self.focused == "zip":
            val = "".join(c for c in val if c.isdigit())[:7]     # digits only, maxlength 7
            if val in ZIP_LOOKUP:                                # the page fills prefecture and city
                self.values["pref"], self.values["city"] = ZIP_LOOKUP[val]
                if self.city_autofill:
                    self.values["city"] = self.city_autofill
        if self.shop and self.focused == "tel":
            val = "".join(c for c in val if c.isdigit() or c == "-")[:13]
        self.values[self.focused] = val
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
            if self.never_clear or (self.stubborn and not self.select_all):
                return
            if self.focused:
                self.values[self.focused] = "" if self.select_all else self.values.get(self.focused, "")[:-1]
            self.select_all = False
        elif code in (123, 122):
            self.select_all = False
        elif code == 112:
            if self.focused and not (self.never_clear or self.stubborn):
                self.values[self.focused] = self.values.get(self.focused, "")[1:]

    def scroll_by(self, dy):
        if self.popup is not None:
            rid, first = self.popup
            self.popup = (rid, max(0, min(len(self.prefs) - 8, first + (4 if dy > 0 else -4))))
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
                if codes == ["113", "29"] and not (self.ctrla_noop or self.stubborn or self.never_clear):
                    self.select_all = True
                elif codes == ["59", "123"] and not self.never_clear:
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
