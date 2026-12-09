"""Reliable form filling on top of the UI tree (see uitree.py).

For every `fill`:
  1. find the element again in the latest tree (ids are per screenshot; elements
     are matched across dumps by resource-id or label),
  2. make it reachable: when it is under the keyboard or outside the visible
     area, hide the keyboard (BACK, only when the keyboard is known to be up)
     or scroll it into view, then dump the tree again,
  3. tap the exact centre of its bounds,
  4. clear what is already there (MOVE_END + DEL x current length),
  5. type, dump again and check the field's value; when it is wrong, repair any
     other field the text landed in and retry once, checking that the target
     really has focus before typing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from . import uitree

SCROLL_TRIES = 4
TYPE_SETTLE = 0.15
SCROLL_SETTLE = 0.45


@dataclass
class FillResult:
    status: str          # ok | unverified | failed
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "unverified")


@dataclass
class TreeSession:
    tree: uitree.UiTree
    executor: object
    dump: Callable[[], str | None]
    sleep: Callable[[float], None]
    log: Callable[[str], None]
    action_delay: float = 0.2
    verify: bool = True
    keyboard_limit: float = 0.55
    tag: str = ""
    stale: bool = False
    typed: bool = False
    dumps: int = 0
    expected: dict = field(default_factory=dict)   # element key -> value typed this step
    _dump_failures: int = 0

    # ---- tree -----------------------------------------------------------------

    def refresh(self) -> bool:
        if self._dump_failures >= 2:
            return False
        xml = self.dump()
        self.dumps += 1
        if not xml:
            self._dump_failures += 1
            return False
        try:
            self.tree = uitree.build_tree(xml, self.tree.screen_w, self.tree.screen_h)
        except uitree.UiTreeError:
            self._dump_failures += 1
            return False
        self._dump_failures = 0
        self.stale = False
        return True

    def locate(self, key: tuple) -> uitree.Element | None:
        if self.stale:
            self.refresh()
        return self.tree.find(key)

    def _keyboard_top(self) -> int | None:
        """Extra limit for apps that are not resized by the keyboard (no WebView to tell)."""
        if not self.typed or (self.tree.has_webview and self.verify):
            return None   # a fresh dump already shows the WebView shrunk by the keyboard
        return int(self.keyboard_limit * self.tree.screen_h)

    def ensure_reachable(self, key: tuple) -> uitree.Element | None:
        el = self.locate(key)
        hid = False
        for _ in range(SCROLL_TRIES):
            if el is None:
                return None
            if self.tree.is_reachable(el, self._keyboard_top()):
                return el
            below = el.center[1] > self.tree.viewport[3] or (
                self._keyboard_top() is not None and el.center[1] > self._keyboard_top())
            if below and not hid and hasattr(self.executor, "hide_keyboard"):
                hid = True
                if self.executor.hide_keyboard():
                    self.log(f"{self.tag} hiding the keyboard to reach {el.describe()}")
                    self.typed = False
                    self.sleep(SCROLL_SETTLE)
                    if not self.refresh():
                        return None
                    el = self.tree.find(key)
                    continue
            self._scroll_towards(el)
            self.sleep(SCROLL_SETTLE)
            if not self.refresh():
                return None
            el = self.tree.find(key)
        if el is not None and self.tree.is_reachable(el, self._keyboard_top()):
            return el
        return None

    def _scroll_towards(self, el: uitree.Element) -> None:
        l, t, r, b = self.tree.viewport if el.in_webview else (0, 0, self.tree.screen_w, self.tree.screen_h)
        kb = self._keyboard_top()
        if kb is not None:
            b = min(b, kb)
        h = max(1, b - t)
        target = t + int(0.35 * h)
        dy = el.center[1] - target
        dy = max(-int(0.6 * h), min(int(0.6 * h), dy))
        mid = (t + b) // 2
        x = (l + r) // 2
        self.log(f"{self.tag} scrolling {'down' if dy > 0 else 'up'} to reach {el.describe()}")
        # a slow swipe scrolls by about the distance travelled (no fling)
        self.executor.swipe(x, mid + dy // 2, x, mid - dy // 2, 600)
        self.stale = True

    # ---- actions --------------------------------------------------------------

    def tap(self, key: tuple) -> bool:
        el = self.ensure_reachable(key)
        if el is None:
            return False
        self.executor.tap(*el.center)
        self.stale = True   # the page may change after any tap
        return True

    def _type(self, el: uitree.Element, text: str, password: bool = False) -> None:
        if el.value and hasattr(self.executor, "clear_field"):
            self.executor.clear_field(len(el.value))
        if password and hasattr(self.executor, "type_secret"):
            self.executor.type_secret(text)
        else:
            self.executor.type_text(text)
        self.typed = True

    def _check(self, key: tuple, text: str, password: bool) -> tuple[bool | None, uitree.Element | None]:
        if not self.refresh():
            return None, None
        el = self.tree.find(key)
        if el is None:
            return None, None
        if password:
            return uitree.masked_matches(text, el.value), el
        return uitree.value_matches(text, el.value), el

    def fill(self, key: tuple, text: str, *, password: bool = False, _repair: bool = True) -> FillResult:
        el = self.ensure_reachable(key)
        if el is None:
            return FillResult("failed", "could not bring the field into view")
        before = {e.key: e.value for e in self.tree.fields}
        self.executor.tap(*el.center)
        if self.action_delay > 0:
            self.sleep(self.action_delay)
        self._type(el, text, password)
        if not self.verify:
            # no read-back: keep the current positions (targets under the keyboard line are
            # scrolled to / reached by hiding the keyboard, which re-reads the tree)
            self.expected[key] = text
            return FillResult("unverified", "not read back: --no-verify")
        self.stale = True
        self.sleep(TYPE_SETTLE)
        ok, now = self._check(key, text, password)
        if ok:
            self.expected[key] = text
            return FillResult("ok")
        if ok is None and (now is None or now.focused or password):
            self.expected[key] = text
            return FillResult("unverified", "the field's value could not be read back")

        # ---- wrong value: repair fields the text landed in, then retry once ----
        shown = now.value if now is not None else ""
        self.log(f"{self.tag} {el.describe()} shows {'(masked)' if password else repr(uitree._clean(shown, 40))} "
                 f"instead of the typed value; retrying")
        if _repair:
            self._repair_others(key, before)
        el = self.ensure_reachable(key)
        if el is None:
            return FillResult("failed", "the field disappeared after a wrong entry")
        for attempt in range(2):
            self.executor.tap(*el.center)
            self.sleep(max(self.action_delay, 0.3))
            if self.refresh():
                el2 = self.tree.find(key)
                if el2 is not None:
                    el = el2
                    if el.focused:
                        break
            if attempt == 1:
                return FillResult("failed", "the field did not take focus")
        self._type(el, text, password)
        self.sleep(TYPE_SETTLE)
        ok, now = self._check(key, text, password)
        if ok or (ok is None and password):
            self.expected[key] = text
            return FillResult("ok" if ok else "unverified", "after one retry")
        return FillResult("failed", "the value was still wrong after one retry")

    def _repair_others(self, key: tuple, before: dict) -> None:
        """Put back fields whose value changed although they were not the target."""
        for e in list(self.tree.fields):
            if e.key == key or e.key not in before or e.value == before[e.key]:
                continue
            want = self.expected.get(e.key, before[e.key])
            if uitree.value_matches(want, e.value):
                continue
            self.log(f"{self.tag} text landed in {e.describe()}; putting it back")
            if want:
                self.fill(e.key, want, password=e.is_password, _repair=False)
            else:
                el = self.ensure_reachable(e.key)
                if el is not None:
                    self.executor.tap(*el.center)
                    self.sleep(self.action_delay)
                    if hasattr(self.executor, "clear_field"):
                        self.executor.clear_field(len(el.value))
                    self.stale = True
