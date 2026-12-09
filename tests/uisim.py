"""A tiny Brave/Chrome registration-form simulator that speaks uiautomator XML.

The XML has the exact shape of `uiautomator dump` output from a Chromium browser
(a WebView whose page content is android.widget.TextView / EditText nodes, the
address bar as an EditText outside the WebView). tests/fixtures/ui_*.xml were
written by brave_form() below. The simulator models what broke on the phone:
a tap outside an input box does not move focus, so typing lands in the previously
focused field; the keyboard resizes the WebView; swipes scroll the page.
"""
from __future__ import annotations

from xml.sax.saxutils import quoteattr

W, H = 1080, 2400
WEB_TOP = 212
WEB_BOTTOM = 2160          # above Brave's bottom toolbar
WEB_BOTTOM_KEYBOARD = 1330  # the keyboard resizes the WebView
FIELDS = [("お名前", "name", "例）山田 太郎"), ("お名前(フリガナ)", "kana", "例）ヤマダ タロウ"),
          ("メールアドレス", "email", ""), ("メールアドレス確認", "email_confirm", ""),
          ("パスワード", "password", "半角英数字8文字以上"), ("パスワード確認", "password_confirm", ""),
          ("電話番号", "tel", "ハイフンなし")]


def node(cls, b, text="", rid="", desc="", pkg="com.brave.browser", clickable=False, focusable=False,
         focused=False, password=False, scrollable=False, checkable=False, checked=False, children=(),
         index=0, hint=None):
    attrs = [("index", str(index)), ("text", text), ("resource-id", rid), ("class", cls), ("package", pkg),
             ("content-desc", desc), ("checkable", str(checkable).lower()), ("checked", str(checked).lower()),
             ("clickable", str(clickable).lower()), ("enabled", "true"), ("focusable", str(focusable).lower()),
             ("focused", str(focused).lower()), ("scrollable", str(scrollable).lower()),
             ("long-clickable", "false"), ("password", str(password).lower()), ("selected", "false")]
    if hint is not None:
        attrs.insert(2, ("hint", hint))
    attrs.append(("bounds", "[%d,%d][%d,%d]" % b))
    a = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs)
    if not children:
        return f"<node {a} />"
    return f"<node {a}>" + "".join(children) + "</node>"


def doc(root):
    return "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation=\"0\">" + root + "</hierarchy>"


def layout(shift=0):
    """Input-box rectangles by resource-id, plus the label rectangles (taps there do nothing)."""
    rects, labels = {}, {}
    y = 380 - shift
    for label, rid, ph in FIELDS:
        labels[rid] = (40, y, 400, y + 50)
        top = y + 100
        rects[rid] = (40, top, 1040, top + 110)
        y = top + 175
    return rects, labels, y


def brave_form(shift=0, web_bottom=WEB_BOTTOM, values=None, focused=None, empty_web=False,
               url="https://example.com/entry?token=SECRET123", submit_label="確認画面へ進む"):
    values = values or {}
    rects, labels, y_end = layout(shift)
    kids = [node("android.widget.TextView", (40, 220 - shift, 1040, 300 - shift), text="会員登録")]
    for label, rid, ph in FIELDS:
        l = labels[rid]
        kids.append(node("android.widget.TextView", l, text=label))
        kids.append(node("android.widget.TextView", (410, l[1] + 5, 480, l[1] + 45), text="必須"))
        if ph:
            kids.append(node("android.widget.TextView", (40, l[1] + 55, 1000, l[1] + 95), text=ph))
        pw = rid.startswith("password")
        val = values.get(rid, "")
        if pw and val:
            val = "•" * len(val)
        kids.append(node("android.widget.EditText", rects[rid], text=val, rid=rid,
                         clickable=True, focusable=True, focused=(focused == rid), password=pw))
    y = y_end
    kids.append(node("android.widget.CheckBox", (40, y, 120, y + 80), checkable=True, clickable=True, focusable=True))
    kids.append(node("android.widget.TextView", (130, y + 10, 900, y + 70), text="利用規約に同意する"))
    y += 140
    kids.append(node("android.widget.Button", (240, y, 840, y + 130), text=submit_label, clickable=True, focusable=True))
    page = node("android.view.View", (0, WEB_TOP - shift, W, y + 400), children=kids)
    web = node("android.webkit.WebView", (0, WEB_TOP, W, web_bottom), text="会員登録 | Example", scrollable=True,
               focusable=True, children=() if empty_web else (page,))
    toolbar = node("android.widget.FrameLayout", (0, 63, W, WEB_TOP), rid="com.brave.browser:id/control_container", children=(
        node("android.widget.ImageButton", (0, 80, 130, 200), desc="ホーム", rid="com.brave.browser:id/home_button", clickable=True, focusable=True),
        node("android.widget.EditText", (140, 90, 900, 190), text=url, rid="com.brave.browser:id/url_bar", clickable=True, focusable=True),
        node("android.widget.ImageButton", (920, 80, 1060, 200), desc="タブを切り替え", rid="com.brave.browser:id/tab_switcher_button", clickable=True, focusable=True),
    ))
    parts = [toolbar, node("android.widget.FrameLayout", (0, WEB_TOP, W, web_bottom),
                           rid="com.brave.browser:id/compositor_view_holder", children=(web,))]
    if web_bottom >= WEB_BOTTOM:
        parts.append(node("android.widget.FrameLayout", (0, web_bottom, W, web_bottom + 150),
                          rid="com.brave.browser:id/bottom_toolbar", children=(
            node("android.widget.ImageButton", (0, web_bottom, 216, web_bottom + 150), desc="戻る", clickable=True, focusable=True),)))
    root = node("android.widget.FrameLayout", (0, 0, W, H), children=(
        node("android.widget.LinearLayout", (0, 63, W, H), children=tuple(parts)),))
    return doc(root)


def inside(r, x, y):
    return r[0] <= x < r[2] and r[1] <= y < r[3]


class FakeBrave:
    """Executor + device for run_agent: tap/type/clear/swipe/back/keyboard_shown/hide_keyboard/dump_ui/observe."""

    def __init__(self, values=None, deaf_taps=0, submit_label="確認画面へ進む", empty_first_dump=False):
        self.values = dict(values or {})
        self.focused = None
        self.keyboard = False
        self.shift = 0
        self.calls = []
        self.deaf_taps = deaf_taps      # the next N taps on a field are ignored (focus does not move)
        self.submit_label = submit_label
        self.empty_first_dump = empty_first_dump
        self.dumps = 0
        self.navigated_back = False

    # -- geometry
    def web_bottom(self):
        return WEB_BOTTOM_KEYBOARD if self.keyboard else WEB_BOTTOM

    def rects(self):
        return layout(self.shift)[0]

    # -- device
    def xml(self):
        self.dumps += 1
        empty = self.empty_first_dump and self.dumps == 1
        return brave_form(self.shift, self.web_bottom(), self.values, self.focused, empty_web=empty,
                          submit_label=self.submit_label)

    def dump_ui(self):
        return self.xml()

    def observe(self, with_tree=True):
        from test_agent import make_png
        return make_png(W, H), (self.xml() if with_tree else None)

    def keyboard_shown(self):
        return self.keyboard

    def hide_keyboard(self):
        if self.keyboard:
            self.back()
            return True
        return False

    # -- input
    def tap(self, x, y):
        self.calls.append(("tap", x, y))
        if not (WEB_TOP <= y < self.web_bottom()):
            return
        for rid, r in self.rects().items():
            if inside(r, x, y):
                if self.deaf_taps > 0:
                    self.deaf_taps -= 1
                    return
                self.focused = rid
                self.keyboard = True
                # Chrome scrolls the focused input above the keyboard
                if r[3] > self.web_bottom():
                    self.shift += r[3] - self.web_bottom() + 40
                return

    def type_text(self, text):
        self.calls.append(("type", text))
        if self.focused:
            self.values[self.focused] = self.values.get(self.focused, "") + text

    def clear_field(self, n):
        self.calls.append(("clear", n))
        if self.focused:
            self.values[self.focused] = self.values.get(self.focused, "")[:-n] if n else self.values.get(self.focused, "")

    def swipe(self, x1, y1, x2, y2, ms=300):
        self.calls.append(("swipe", x1, y1, x2, y2, ms))
        self.shift = max(0, self.shift + (y1 - y2))

    def back(self):
        self.calls.append(("back",))
        if self.keyboard:
            self.keyboard = False
        else:
            self.navigated_back = True
