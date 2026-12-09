"""Reliable form filling on top of the UI tree (see uitree.py).

What went wrong on a real phone (v0.1.4) and how this module avoids it:

* Off-by-one focus: text was inserted right after the tap, before the page had
  moved focus, so every value landed in the previous field. Now each tap is
  followed by a wait for focus: the IME "start input" counter from
  `dumpsys input_method` (cheap) must change, otherwise the tap is repeated once,
  and only then is text inserted.
* Keyboard apps rewriting text: `input text` went through a Japanese keyboard in
  kana mode. All text is now pasted from the clipboard (executor.type_text).
* Unstable ids: element numbers were per dump. Registry gives every element a
  stable id for the whole run (matched by resource-id / label and position on the
  page) and keeps a ledger (filled + checked, failed, password left for the user).
* Browsers only expose on-screen fields: the page is scrolled in steps and every
  dump is merged into the registry.
* Speed: one UI dump per group of fields (the dump that checks the values is
  reused to find the next targets), no fixed sleeps, the clipboard is filled in
  parallel with the tap.
"""
from __future__ import annotations

import re
import threading
import time
import dataclasses
from dataclasses import dataclass, field
from typing import Callable

from . import uitree

FOCUS_TIMEOUT = 1.5
FOCUS_POLL = 0.05
FOCUS_FALLBACK_WAIT = 0.6   # when the focus counter cannot be read
SCROLL_TRIES = 5
SELECT_SCROLLS = 14
POPUP_MARGIN = 0.07          # share of the screen height an autofill bar (Dashlane, Google) may cover
                             # above the keyboard
MAX_ATTEMPTS = 3             # times text is typed into one field; then it is given up (never appended forever)
AUTOFILL_WAIT = 0.8          # after the postal code the shop's script may fill city / town by itself
POSTAL_RE = re.compile(r"郵便|〒|zip|postal|postcode", re.I)
MAX_ATTEMPTS = 3             # times text is typed into one field; then it is given up (never appended forever)
AUTOFILL_WAIT = 0.8          # after the postal code the shop's script may fill city / town by itself
POSTAL_RE = re.compile(r"郵便|〒|zip|postal|postcode", re.I)
KB_SETTLE = 0.4              # the keyboard slides in (Simeji): let the layout settle before the next tap


@dataclass
class FillResult:
    status: str          # ok | unverified | failed | pending
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "unverified", "pending")


# --------------------------------------------------------------------------
# stable ids + ledger
# --------------------------------------------------------------------------

def _same_box(a, b, tol: int = 6) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _weak_label(label: str, e: "uitree.Element | None" = None) -> bool:
    """A label that is only a placeholder like 例）1-2-3 or the HTML id (the real label is off
    the screen)."""
    t = (label or "").strip()
    if e is not None and t and t in (e.rid, getattr(e, "hint", "")):
        return True
    return not t or t.startswith(("例", "e.g.", "Ex"))


@dataclass
class Entry:
    sid: int
    kind: str
    label: str
    rid: str
    page_y: int
    fixed: bool = False          # outside the scrolling page (toolbar)
    sticky: bool = False         # inside the page but does not move when it scrolls (fixed header)
    required: bool = False
    password: bool = False
    status: str = ""             # "" | ok | unverified | failed | skipped
    note: str = ""
    expected: str | None = None
    attempts: int = 0            # times text was typed into it (a failed field is not tried forever)
    swept: bool = False          # the final re-check already ran for it
    asked: bool = False          # shown to Grok at least once
    value: str = ""
    checked: bool = False
    last: object = None          # the element as last seen (screen bounds at self.page_y)

    @property
    def gaveup(self) -> bool:
        return self.status == "failed" and self.attempts >= MAX_ATTEMPTS

    def ledger(self) -> str:
        if self.gaveup:
            return f"FAILED after {self.attempts} tries: {self.note}. Given up: do not try this field again"
        if self.status == "ok":
            return "done, value checked"
        if self.status == "unverified":
            return "filled (could not read back)"
        if self.status == "failed":
            return f"FAILED: {self.note}" if self.note else "FAILED"
        if self.status == "skipped":
            return self.note or "skipped"
        return ""


def _sig(e: uitree.Element) -> tuple:
    return (e.kind, e.rid) if e.rid else (e.kind, uitree.norm_value(e.label))


def _esig(en: "Entry") -> tuple:
    return (en.kind, en.rid) if en.rid else (en.kind, uitree.norm_value(en.label))


class Registry:
    """Stable element ids across dumps and scrolling, plus the field ledger."""

    def __init__(self, tolerance: int = 220) -> None:
        self.entries: dict[int, Entry] = {}
        self.offset = 0          # page scroll offset (pixels) of the latest dump
        self.next_id = 1
        self.tolerance = tolerance

    def assign(self, tree: uitree.UiTree, expected_delta: int = 0) -> list[int]:
        """Give the tree's elements stable ids (in place). Returns ids seen for the first time."""
        scrolling = [e for e in tree.elements if e.in_webview or not tree.has_webview]
        groups: dict[tuple, list] = {}
        for e in scrolling:
            groups.setdefault(_sig(e), []).append(e)
        deltas = []
        for sig, els in groups.items():
            ents = [en for en in self.entries.values() if not en.fixed and not en.sticky and _esig(en) == sig]
            if len(els) == 1 and len(ents) == 1:
                deltas.append(ents[0].page_y - els[0].center[1])
        if deltas:
            deltas.sort()
            offset = deltas[len(deltas) // 2]
        else:
            offset = self.offset + expected_delta
        moved = abs(offset - self.offset) > 30
        self.offset = offset
        used: set[int] = set()
        new: list[int] = []
        order = sorted(tree.elements, key=lambda x: (x.bounds[1], x.bounds[0]))
        match: dict[int, Entry] = {}

        def page_y(e):
            fixed = not (e.in_webview or not tree.has_webview)
            return fixed, e.center[1] + (0 if fixed else offset)

        def free(en, fixed, kind):
            return en.sid not in used and en.fixed == fixed and en.kind == kind

        def same_nature(en, e):
            # a password box never takes over the entry of a normal field (or the other way round)
            return en.last is None or en.kind != "field" or bool(en.last.is_password) == bool(e.is_password)

        # 1) sticky things (a position:fixed header): same signature and the same place on the
        #    screen although the page scrolled
        for k, e in enumerate(order):
            if k in match:
                continue
            fixed, _py = page_y(e)
            for en in self.entries.values():
                if not free(en, fixed, e.kind) or _esig(en) != _sig(e) or en.last is None:
                    continue
                if en.sticky or (moved and _same_box(en.last.bounds, e.bounds)):
                    en.sticky = True
                    match[k] = en
                    used.add(en.sid)
                    break
        # 2) same signature, near the same page position
        for k, e in enumerate(order):
            if k in match:
                continue
            fixed, py = page_y(e)
            sig = _sig(e)
            best, dist = None, None
            for en in self.entries.values():
                if not free(en, fixed, e.kind) or _esig(en) != sig or en.sticky or not same_nature(en, e):
                    continue
                d = abs(en.page_y - py)
                if d <= self.tolerance and (dist is None or d < dist):
                    best, dist = en, d
            if best is not None:
                match[k] = best
                used.add(best.sid)
        # 3) same kind at the same page position and column, label changed (its label text
        #    scrolled off the screen, or came back)
        for k, e in enumerate(order):
            if k in match:
                continue
            fixed, py = page_y(e)
            best, dist = None, None
            for en in self.entries.values():
                if not free(en, fixed, e.kind) or en.sticky or en.last is None or not same_nature(en, e):
                    continue
                if e.rid and en.rid and e.rid != en.rid:
                    continue
                d = abs(en.page_y - py)
                lb = en.last.bounds
                if d <= 40 and abs(lb[0] - e.bounds[0]) <= 40 and abs(lb[2] - e.bounds[2]) <= 40 \
                        and (dist is None or d < dist):
                    best, dist = en, d
            if best is not None:
                match[k] = best
                used.add(best.sid)
        for k, e in enumerate(order):
            fixed, py = page_y(e)
            best = match.get(k)
            if best is None:
                best = Entry(self.next_id, e.kind, e.label, e.rid, py, fixed)
                self.entries[best.sid] = best
                self.next_id += 1
                new.append(best.sid)
            # a label seen with the whole block on screen is better than a partial one
            if e.label and (not best.label or not _weak_label(e.label, e)
                            or _weak_label(best.label, best.last)):
                best.label = e.label
            best.page_y = py
            best.required = best.required or e.required
            best.password = e.kind == "field" and e.is_password     # what the node says now, never sticky
            best.value, best.checked = e.value, e.checked
            e.id = best.sid
            e.label = best.label or e.label
            best.last = e
        tree.elements.sort(key=lambda x: (x.bounds[1], x.bounds[0]))
        return new

    def get(self, sid: int | None) -> Entry | None:
        return self.entries.get(sid) if sid is not None else None

    @property
    def ids(self) -> set[int]:
        return set(self.entries)

    def offscreen_summary(self, tree: uitree.UiTree) -> str:
        on = {e.id for e in tree.elements}
        lines = []
        for en in sorted(self.entries.values(), key=lambda x: x.page_y):
            if en.sid in on or en.fixed or en.kind == "button":
                continue
            where = "above" if en.page_y < self.offset else "below"
            s = f"[{en.sid}] {en.kind} \"{en.label}\" ({where})"
            if en.ledger():
                s += f" [{en.ledger()}]"
            elif en.kind in ("field", "select"):
                s += " [not filled]" + (" required" if en.required else "")
            lines.append(s)
        return "\n".join(lines)

    def status_map(self) -> dict:
        return {sid: en.ledger() for sid, en in self.entries.items() if en.ledger()}

    def confirm_source(self, sid: int) -> str | None:
        """For "メールアドレス確認" / "…（確認用）" / "confirm …": the text typed into the field it confirms
        (the nearest field above whose label is the same without the confirm word)."""
        en = self.entries.get(sid)
        if en is None or en.kind != "field":
            return None
        stem = re.sub(r"[（(]?(確認用?|再入力|もう一度|confirm(ation)?|re-?enter)[）)]?", "", en.label or "",
                      flags=re.I).strip(" /:：・")
        if not stem or stem == (en.label or "").strip():
            return None
        stem_n = uitree.norm_value(stem)
        best = None
        for o in self.entries.values():
            if o.sid == sid or o.kind != "field" or o.password or not o.expected or o.page_y >= en.page_y:
                continue
            if uitree.norm_value(o.label) == stem_n and (best is None or o.page_y > best.page_y):
                best = o
        return best.expected if best else None

    def problems(self) -> list[tuple[str, str]]:
        """(label, why) for every non-password field that is still empty or does not show what was typed:
        fields Grok tried to fill and required fields. Read from the latest value seen of each."""
        out = []
        for en in sorted(self.entries.values(), key=lambda x: x.page_y):
            if en.kind not in ("field", "select") or en.password or en.fixed or en.sticky \
                    or en.status in ("ok", "skipped"):
                continue
            if en.expected is None and not en.required:
                continue
            shown = (en.value or "").strip()
            if en.expected is not None and shown and uitree.value_matches(en.expected, shown):
                continue
            if not shown:
                out.append((en.label or en.rid or f"#{en.sid}", en.note or "was not filled"))
            elif en.expected is not None:
                out.append((en.label or en.rid or f"#{en.sid}",
                            f"shows {uitree._clean(shown, 24)!r}, not the intended value"
                            + (f"; {en.note}" if en.note else "")))
        return out

    def unfilled_required(self) -> list[str]:
        return [en.label for en in sorted(self.entries.values(), key=lambda x: x.page_y)
                if en.kind in ("field", "select") and en.required and not en.password
                and en.status not in ("ok", "unverified", "skipped") and not (en.value or "").strip()]


# --------------------------------------------------------------------------
# executing on the tree
# --------------------------------------------------------------------------

@dataclass
class TreeSession:
    tree: uitree.UiTree
    registry: Registry
    executor: object
    dump: Callable[[], str | None]
    sleep: Callable[[float], None]
    log: Callable[[str], None]
    clock: Callable[[], float] = time.monotonic
    verify: bool = True
    keyboard_limit: float = 0.55
    tag: str = ""
    dirty: bool = False          # input happened after the latest dump (values may be stale)
    moved: bool = False          # the layout may have changed (scroll, popup, button)
    kb_up: bool | None = None
    dumps: int = 0
    pending: dict = field(default_factory=dict)     # sid -> (text, password)
    pending_checks: dict = field(default_factory=dict)  # sid -> expected checked
    before: dict = field(default_factory=dict)      # sid -> value at the start of a group
    results: dict = field(default_factory=dict)     # sid -> FillResult (this batch)
    pending_selects: dict = field(default_factory=dict)  # sid -> option
    full_bottom: int = 0         # WebView bottom without the keyboard
    kb_bottom: int = 0           # WebView bottom with the keyboard up (once seen)
    last_scroll: tuple = (0, 0)  # (asked, moved) pixels of the latest page scroll
    settle_until: float = 0.0    # no taps before this time (keyboard still sliding in)
    autofill_due: float | None = None   # the postal code was typed: the page may fill other fields soon
    _dump_failures: int = 0

    def __post_init__(self) -> None:
        self._note_viewport(self.tree)

    def _note_viewport(self, tree: uitree.UiTree) -> None:
        if tree.has_webview:
            self.full_bottom = max(self.full_bottom, tree.viewport[3])

    # ---- tree -----------------------------------------------------------------

    def set_tree(self, tree: uitree.UiTree) -> None:
        self.tree, self.dirty, self.moved = tree, False, False
        self._note_viewport(tree)

    def refresh(self, expected_delta: int = 0) -> bool:
        if self._dump_failures >= 2:
            return False
        xml = self.dump()
        self.dumps += 1
        if not xml:
            self._dump_failures += 1
            return False
        try:
            tree = uitree.build_tree(xml, self.tree.screen_w, self.tree.screen_h)
        except uitree.UiTreeError:
            self._dump_failures += 1
            return False
        self.registry.assign(tree, expected_delta)
        self._dump_failures = 0
        self.tree, self.dirty, self.moved = tree, False, False
        self._note_viewport(tree)
        if tree.has_webview and self.full_bottom:
            # a focused field does not mean the keyboard is up (BACK hides it, focus stays);
            # the WebView shrinking does
            self.kb_up = tree.viewport[3] < self.full_bottom - 150
            if self.kb_up:
                self.kb_bottom = tree.viewport[3]
        elif tree.focused_field() is not None:
            self.kb_up = True
        return True

    def locate(self, sid: int) -> uitree.Element | None:
        if self.moved:
            self.refresh()
        return self.tree.by_id(sid)

    def _kb_line(self) -> int:
        """Where the WebView ends while the keyboard is up (seen earlier, else the configured guess)."""
        return self.kb_bottom or int(self.keyboard_limit * self.tree.screen_h)

    def _popup_margin(self) -> int:
        return int(POPUP_MARGIN * self.tree.screen_h)

    def _keyboard_top(self) -> int | None:
        if not self.kb_up:
            return None
        return int(self.keyboard_limit * self.tree.screen_h)

    def _viewport(self, in_webview: bool) -> tuple[int, int, int, int]:
        """Visible area for targets: the keyboard line when it is up (the tree may predate it),
        the full WebView height after it was hidden (no new dump needed for that)."""
        l, t, r, b = self.tree.viewport if in_webview else (0, 0, self.tree.screen_w, self.tree.screen_h)
        kb = self._keyboard_top()
        if kb is not None:
            # trust the tree only if it was dumped with the keyboard up (the WebView had shrunk)
            if not (self.tree.has_webview and not self.moved and self.full_bottom
                    and self.tree.viewport[3] < self.full_bottom - 150):
                b = min(b, kb)
            if in_webview:
                b -= self._popup_margin()     # an autofill bar may sit on top of the keyboard
        elif in_webview and self.full_bottom:
            b = max(b, self.full_bottom)
        return l, t, r, b

    def hide_keyboard(self) -> bool:
        """Positions of page content do not change when the keyboard goes away, so no new dump."""
        if not hasattr(self.executor, "hide_keyboard"):
            return False
        hid = self.executor.hide_keyboard()
        self.kb_up = False
        return bool(hid)

    def scroll_by(self, dy: int, in_webview: bool = True) -> None:
        """Scroll the page content up by dy pixels (dy > 0 reveals content below)."""
        l, t, r, b = self._viewport(in_webview)
        h = max(1, b - t)
        dy = max(-int(0.75 * h), min(int(0.75 * h), int(dy)))
        if dy == 0:
            return
        x = (l + r) // 2
        y0 = t + h // 2 + dy // 2
        y1 = t + h // 2 - dy // 2
        if hasattr(self.executor, "scroll_page"):
            self.executor.scroll_page(x, y0, y1)
        else:
            self.executor.swipe(x, y0, x, y1, 600)
        self.dirty = self.moved = True

    def _ghost(self, entry: Entry) -> uitree.Element | None:
        """The element where it must be now (from where it was last seen and the scroll offset)."""
        last = entry.last
        if last is None or entry.fixed or not self.full_bottom:
            return None
        dy = (entry.page_y - self.registry.offset) - last.center[1]
        l, t, r, b = last.bounds
        g = dataclasses.replace(last, bounds=(l, t + dy, r, b + dy), id=entry.sid)
        vt = self.tree.viewport[1]
        return g if vt + 8 <= g.center[1] <= self.full_bottom - 8 else None

    def ensure_reachable(self, sid: int) -> uitree.Element | None:
        def inside(e: uitree.Element | None) -> bool:
            if e is None:
                return False
            l, t, r, b = self._viewport(e.in_webview)
            x, y = e.center
            return l <= x < r and t + 8 <= y <= b - 8

        for _ in range(SCROLL_TRIES):
            el = self.locate(sid)
            entry = self.registry.get(sid)
            if inside(el):
                return el
            if entry is None:
                return None
            if entry.sticky or entry.fixed:
                # a fixed header or the toolbar: scrolling never brings it anywhere
                if el is not None and self.tree.is_reachable(el, self._keyboard_top()):
                    return el
                self.log(f"{self.tag} #{sid} \"{entry.label}\" stays fixed on the screen; not scrolling to it")
                return None
            if el is None and not self.moved:
                ghost = self._ghost(entry)      # where it must be (the tree may predate a change)
                if inside(ghost):
                    self.tree.elements.append(ghost)
                    return ghost
            if self.kb_up is not False and not self.moved:
                # Content does not move when the keyboard goes away: no check, scroll or dump
                cand = el if el is not None else self._ghost(entry)
                if cand is not None and self.hide_keyboard():
                    self.log(f"{self.tag} hiding the keyboard to reach #{sid} \"{entry.label}\"")
                    if inside(cand):
                        if el is None:
                            self.tree.elements.append(cand)
                        return cand
            # anything typed must be checked while it is still on screen
            self.flush()
            el = self.tree.by_id(sid)
            if inside(el):
                return el
            if self.kb_up is not False:
                # Content does not move when the keyboard goes away, so a position seen earlier
                # (or in the tree just read) is still good: no scroll and no new dump needed.
                cand = el if el is not None else (None if self.moved else self._ghost(entry))
                if cand is not None and self.hide_keyboard():
                    self.log(f"{self.tag} hiding the keyboard to reach #{sid} \"{entry.label}\"")
                    l, t, r, b = self._viewport(cand.in_webview)
                    if t + 8 <= cand.center[1] <= b - 8:
                        if el is None:
                            self.tree.elements.append(cand)
                        return cand
            l, t, r, b = self._viewport(True)
            target = t + int(0.35 * (b - t))
            cur = el.center[1] if el is not None else entry.page_y - self.registry.offset
            dy = cur - target
            self.log(f"{self.tag} scrolling {'down' if dy > 0 else 'up'} to #{sid} \"{entry.label}\"")
            off0 = self.registry.offset
            before = tuple(sorted((e.id, e.bounds) for e in self.tree.elements))
            self.scroll_by(dy)
            if not self.refresh(expected_delta=dy):
                break
            after = tuple(sorted((e.id, e.bounds) for e in self.tree.elements))
            if abs(self.registry.offset - off0) < 10 and after == before:
                self.log(f"{self.tag} the page did not move; giving up on #{sid}")
                break
        el = self.tree.by_id(sid)
        return el if el is not None and self.tree.is_reachable(el, self._keyboard_top()) else None

    # ---- focus ------------------------------------------------------------------

    def _wait_focus(self, token0: str | None) -> bool | None:
        """True when the focus counter changed, False on timeout, None when it cannot be read."""
        if token0 is None or not hasattr(self.executor, "input_token"):
            self.sleep(FOCUS_FALLBACK_WAIT)
            return None
        end = self.clock() + FOCUS_TIMEOUT
        while self.clock() < end:
            tok = self.executor.input_token()
            if tok is None:
                return None
            if tok != token0:
                return True
            self.sleep(FOCUS_POLL)
        return False

    def _settle(self) -> None:
        wait = self.settle_until - self.clock()
        if wait > 0:
            self.sleep(wait)

    def _tap_focus(self, el: uitree.Element) -> bool | None:
        self._settle()
        x, y = el.center
        if hasattr(self.executor, "tap_and_token"):
            tok = self.executor.tap_and_token(x, y)
        else:
            tok = None
            self.executor.tap(x, y)
        self.dirty = True
        got = self._wait_focus(tok)
        if got is False and el.focused:
            return True   # it already had focus, so nothing restarted
        return got

    def _focus(self, sid: int, el: uitree.Element) -> bool:
        """Tap the field and make sure it has focus before any text goes in."""
        got = self._tap_focus(el)
        if got is True:
            self.kb_up = True
            return True
        if got is None:
            # no cheap signal: check with the tree when it matters (strict) – see _refill
            self.kb_up = True
            return True
        # the counter did not move: look at the tree, tap again once
        if self.refresh():
            cur = self.tree.by_id(sid)
            if cur is not None and cur.focused:
                self.kb_up = True
                return True
            if cur is not None:
                el = cur
        self.log(f"{self.tag} #{sid} did not take focus; tapping again")
        got = self._tap_focus(el)
        if got is not False:
            self.kb_up = True
            return True
        if self.refresh():
            cur = self.tree.by_id(sid)
            return bool(cur is not None and cur.focused)
        return False

    # ---- text ---------------------------------------------------------------------

    def _insert(self, el: uitree.Element, text: str, password: bool, clip: threading.Thread | None,
                clip_err: list, cleared: bool = False) -> None:
        if clip is not None:
            clip.join()
            if clip_err:
                raise clip_err[0]
        if not cleared:
            sel = False
            if hasattr(self.executor, "select_all_delete"):
                sel = self.executor.select_all_delete()
            # Ctrl+A + DEL does not empty every WebView <input>: with text in the box, also
            # END + DEL x length (select-all alone is never trusted)
            if (el.value or "") and hasattr(self.executor, "clear_field"):
                self.executor.clear_field(len(el.value) + 4)
            elif not sel and (el.value or "") and hasattr(self.executor, "clear_field"):
                self.executor.clear_field(len(el.value))
        if clip is not None:
            self.executor.paste()
            if password:
                try:
                    self.executor.set_clipboard("")
                except Exception:
                    pass
        elif password and hasattr(self.executor, "type_secret"):
            self.executor.type_secret(text)
        else:
            self.executor.type_text(text)
        self.dirty = True

    def _clear_verified(self, sid: int, el: uitree.Element) -> tuple[uitree.Element, bool]:
        """Empty a field that has text in it, and READ it back before anything is pasted.

        Try 1: select-all + DEL, then END + DEL x length. Try 2: Shift+END + DEL, then HOME + forward-DEL
        x length. (True, element) when the box is empty (or cannot be read: the read-back after the
        paste decides); (False, element) when text remains: nothing is pasted then.
        """
        for k in range(2):
            n = len(el.value or "") + 4
            if k == 0:
                if hasattr(self.executor, "select_all_delete"):
                    self.executor.select_all_delete()
                if hasattr(self.executor, "clear_field"):
                    self.executor.clear_field(n)
            else:
                if hasattr(self.executor, "clear_field_alt"):
                    self.executor.clear_field_alt(n)
                elif hasattr(self.executor, "clear_field"):
                    self.executor.clear_field(n + 8)
            self.dirty = True
            if not self.refresh():
                return el, True
            cur = self.tree.by_id(sid)
            if cur is None:
                return el, True
            el = cur
            if not (el.value or "").strip():
                return el, True
            self.log(f"{self.tag} #{sid} still shows {uitree._clean(el.value, 24)!r} after clearing"
                     f"{'; trying another way' if k == 0 else ''}")
        return el, False

    def _after_postal(self, sid: int) -> None:
        """The postal code was typed: wait a moment, then read the page again, because the shop's own
        script may have filled 市区町村 / the street by itself (those must not be typed on top)."""
        if self.autofill_due is None:
            return
        entry = self.registry.get(sid)
        if entry is not None and POSTAL_RE.search(f"{entry.label} {entry.rid}"):
            return
        wait = self.autofill_due - self.clock()
        if wait > 0:
            self.sleep(wait)
        self.autofill_due = None
        self.log(f"{self.tag} the postal code was entered: reading the page again (the shop may have "
                 "filled city / street by itself)")
        self.flush()
        if self.dirty or self.moved:
            self.refresh()

    def _start_clipboard(self, text: str) -> tuple[threading.Thread | None, list]:
        """Fill the clipboard in parallel with the tap (both take a few hundred ms)."""
        if not (hasattr(self.executor, "set_clipboard") and hasattr(self.executor, "paste")):
            return None, []
        err: list = []

        def work() -> None:
            try:
                self.executor.set_clipboard(text)
            except Exception as e:  # reported when joined
                err.append(e)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t, err

    def fill(self, sid: int, text: str, *, password: bool = False) -> FillResult:
        self._after_postal(sid)
        el = self.ensure_reachable(sid)
        if el is None:
            return self._result(sid, FillResult("failed", "could not bring the field into view"))
        if el.kind != "field":
            return self._result(sid, FillResult("failed", f"#{sid} is not a text field ({el.kind})"))
        entry = self.registry.get(sid)
        if not password and sid not in self.pending and (el.value or "").strip() \
                and uitree.value_matches(text, el.value):
            # already there (typed earlier, or filled by the page itself): do not touch it
            if entry is not None:
                entry.expected = text
            return self._result(sid, FillResult("ok", "already shows the value"))
        if not self.pending:
            self.before = {e.id: e.value for e in self.tree.inputs}
        if entry is not None:
            entry.attempts += 1
            entry.expected = text
        kb_before = self.kb_up
        clip, err = self._start_clipboard(text)
        focused = self._focus(sid, el)
        if kb_before is not True:
            # the keyboard (and maybe an autofill bar) is sliding in and the page may shift
            self.settle_until = self.clock() + KB_SETTLE
        if not focused:
            if clip is not None:
                clip.join()
            self.flush()
            return self._result(sid, FillResult("failed", "the field did not take focus"))
        cleared = False
        if (el.value or "").strip():
            el, ok = self._clear_verified(sid, el)
            if not ok:
                if clip is not None:
                    clip.join()
                return self._result(sid, FillResult(
                    "failed", f"could not empty the field (still shows {uitree._clean(el.value, 24)!r}); "
                              "nothing was added"))
            cleared = True
        try:
            self._insert(el, text, password, clip, err, cleared=cleared)
        except Exception as e:
            if clip is not None and err and hasattr(self.executor, "type_text"):
                # no clipboard tool: the executor falls back by itself
                self._insert(el, text, password, None, [], cleared=cleared)
            else:
                raise
        self.pending[sid] = (text, password)
        if entry is not None:
            entry.expected = text
            if POSTAL_RE.search(f"{entry.label} {entry.rid}"):
                self.autofill_due = self.clock() + AUTOFILL_WAIT
        if not self.verify:
            return self._result(sid, FillResult("unverified", "not read back: --no-verify"))
        # a field low on the screen makes the page scroll when the keyboard appears: check now
        if kb_before is not True and el.bounds[3] > self._kb_line():
            self.flush()
            return self.results.get(sid, FillResult("pending"))
        return FillResult("pending")

    def _refill(self, sid: int, text: str, password: bool) -> FillResult:
        """Slow, strict path for a wrong value: tap, confirm focus IN THE TREE, EMPTY the field and read
        that back, paste, read back. At most two rounds; text is never added on top of old text."""
        entry = self.registry.get(sid)
        cur = None
        for attempt in range(2):
            el = self.ensure_reachable(sid)
            if el is None:
                return FillResult("failed", "could not bring the field into view")
            if entry is not None:
                entry.attempts += 1
            clip, err = self._start_clipboard(text)
            self._tap_focus(el)
            ok_focus = False
            if self.refresh():
                cur = self.tree.by_id(sid)
                ok_focus = bool(cur is not None and cur.focused)
                el = cur or el
            if not ok_focus:
                if clip is not None:
                    clip.join()
                if attempt == 1:
                    return FillResult("failed", "the field did not take focus")
                continue
            if self._matches(el, text, password) is True:
                if clip is not None:
                    clip.join()
                return FillResult("ok", "already correct")
            cleared = False
            if (el.value or "").strip():
                el, ok = self._clear_verified(sid, el)
                if not ok:
                    if clip is not None:
                        clip.join()
                    shown = "(masked)" if password else repr(uitree._clean(el.value, 24))
                    return FillResult("failed", f"could not empty the field (still shows {shown}); "
                                                "nothing was added")
                cleared = True
            self._insert(el, text, password, clip, err, cleared=cleared)
            if self.refresh():
                cur = self.tree.by_id(sid)
                if cur is not None and self._matches(cur, text, password) is not False:
                    return FillResult("ok", "after a retry")
            if attempt == 1:
                shown = "(masked)" if password else repr(uitree._clean(cur.value if cur else "", 30))
                return FillResult("failed", f"the field shows {shown}")
        return FillResult("failed", "the value was still wrong after a retry")

    @staticmethod
    def _matches(el: uitree.Element, text: str, password: bool) -> bool | None:
        if password or el.is_password:
            return uitree.masked_matches(text, el.value)
        return uitree.value_matches(text, el.value)

    def _result(self, sid: int, r: FillResult) -> FillResult:
        self.results[sid] = r
        entry = self.registry.get(sid)
        if entry is not None and r.status != "pending":
            entry.status = "ok" if r.status == "ok" else r.status
            entry.note = r.note
        return r

    def flush(self) -> None:
        """Read the tree once and check every field filled since the last check; repair what is wrong."""
        if not self.pending and not self.pending_checks and not self.pending_selects:
            return
        pending, self.pending = self.pending, {}
        checks, self.pending_checks = self.pending_checks, {}
        selects, self.pending_selects = self.pending_selects, {}
        if not self.refresh():
            for sid in pending:
                self._result(sid, FillResult("unverified", "the UI tree could not be read"))
            return
        wrong = []
        for sid, (text, pw) in pending.items():
            el = self.tree.by_id(sid)
            if el is None:
                self._result(sid, FillResult("unverified", "scrolled out of view before the check"))
                continue
            m = self._matches(el, text, pw)
            if m is None:
                self._result(sid, FillResult("unverified", "the value cannot be read back"))
            elif m:
                self._result(sid, FillResult("ok"))
            else:
                wrong.append((sid, text, pw, el.value))
        # fields that changed although nothing was meant for them (text landed in the wrong place)
        polluted = []
        postal = any(POSTAL_RE.search(f"{(self.registry.get(i).label if self.registry.get(i) else '')} "
                                      f"{(self.registry.get(i).rid if self.registry.get(i) else '')}")
                     for i in pending)
        for e in self.tree.inputs:
            if postal:
                break      # the page fills city / town after the postal code: not text that landed by mistake
            if e.kind != "field" or e.id in pending or e.id not in self.before or e.value == self.before[e.id]:
                continue
            entry = self.registry.get(e.id)
            want = entry.expected if (entry and entry.expected is not None) else self.before[e.id]
            if not uitree.value_matches(want or "", e.value):
                polluted.append((e.id, want or "", e.is_password))
        self.before = {}
        for sid, want, pw in polluted:
            self.log(f"{self.tag} text landed in #{sid} by mistake; putting it back")
            if want:
                self._refill(sid, want, pw)
            else:
                el = self.ensure_reachable(sid)
                if el is not None and self._focus(sid, el):
                    if not (hasattr(self.executor, "select_all_delete") and self.executor.select_all_delete()):
                        if hasattr(self.executor, "clear_field"):
                            self.executor.clear_field(len(el.value))
                    self.dirty = True
        for sid, text, pw, shown in wrong:
            self.log(f"{self.tag} #{sid} shows {'(masked)' if pw else repr(uitree._clean(shown, 40))} "
                     f"instead of the typed value; retrying")
            self._result(sid, self._refill(sid, text, pw))
        for sid, opt in selects.items():
            el = self.tree.by_id(sid)
            if el is None:
                self._result(sid, FillResult("unverified", "chosen; scrolled out of view before the check"))
            elif uitree.value_matches(opt, el.value):
                self._result(sid, FillResult("ok"))
            else:
                self._result(sid, FillResult("failed", f"shows {uitree._clean(el.value, 30)!r}"))
        for sid, want in checks.items():
            el = self.tree.by_id(sid)
            if el is not None:
                self._result(sid, FillResult("ok" if el.checked == want else "failed",
                                             "" if el.checked == want else "the check mark did not change"))

    # ---- other element actions ---------------------------------------------------

    def tap(self, sid: int) -> FillResult:
        el = self.ensure_reachable(sid)
        if el is None:
            return self._result(sid, FillResult("failed", "could not bring the element into view"))
        if el.kind in ("check", "radio"):
            want = True if el.kind == "radio" else not el.checked
            self.executor.tap(*el.center)
            self.dirty = True
            self.pending_checks[sid] = want
            return FillResult("pending")
        self.flush()
        el = self.locate(sid) or el
        self.executor.tap(*el.center)
        self.dirty = self.moved = True
        return self._result(sid, FillResult("ok"))

    def select(self, sid: int, option: str) -> FillResult:
        """Open a dropdown (e.g. 都道府県), find the option (scrolling its list) and pick it."""
        el = self.ensure_reachable(sid)
        if el is None:
            return self._result(sid, FillResult("failed", "could not bring the dropdown into view"))
        if el.kind != "select":
            return self._result(sid, FillResult("failed", f"#{sid} is not a dropdown ({el.kind})"))
        entry = self.registry.get(sid)
        if entry is not None:
            entry.expected = option
        if uitree.value_matches(option, el.value):
            return self._result(sid, FillResult("ok", "already chosen"))
        # the page does not move under the popup, so typed fields are checked afterwards
        if self.moved:
            self.flush()
        el = self.locate(sid) or el
        if self.kb_up is not False:
            self.hide_keyboard()
        page_tree, page_offset = self.tree, self.registry.offset
        self._settle()
        self.executor.tap(*el.center)
        self.dirty = self.moved = True
        want = uitree.norm_value(option)
        page_keys = {(n.text, n.desc, n.bounds) for n in page_tree.nodes}
        last_sig = None
        opened = False
        down = True
        for i in range(SELECT_SCROLLS + 1):
            if not self._read_popup():
                return self._result(sid, FillResult("failed", "the option list could not be read"))
            # only rows of the list that opened count, never text of the page under it
            rows = [n for n in self.tree.nodes if (n.text or n.desc) and n.area > 0
                    and (n.text, n.desc, n.bounds) not in page_keys]
            if not rows and i == 0 and not opened:
                self.sleep(0.4)
                if not self._read_popup():
                    return self._result(sid, FillResult("failed", "the option list could not be read"))
                rows = [n for n in self.tree.nodes if (n.text or n.desc) and n.area > 0
                        and (n.text, n.desc, n.bounds) not in page_keys]
            if not rows and not opened:
                self.tree, self.registry.offset = page_tree, page_offset
                self.dirty, self.moved = True, True
                return self._result(sid, FillResult("failed", "the dropdown did not open"))
            opened = True
            hit = None
            for n in rows:
                if uitree.norm_value(n.text or n.desc) == want:
                    hit = n
                    break
            if hit is None:
                # 東京 -> 東京都 is fine, but only one row may fit
                near = [n for n in rows if want and want in uitree.norm_value(n.text or n.desc)
                        and len(uitree.norm_value(n.text or n.desc)) <= len(want) + 2]
                if len(near) == 1:
                    hit = near[0]
            if hit is not None:
                self.executor.tap(*hit.center)
                # the page under the popup did not move: keep its tree, check the choice later
                self.tree, self.registry.offset = page_tree, page_offset
                self.dirty, self.moved = True, False
                self.pending_selects[sid] = option
                return FillResult("pending")
            lists = [n for n in self.tree.nodes if n.scrollable and not n.is_webview and n.area > 0]
            sig = tuple((n.text or "") for n in self.tree.nodes if n.text)[:40]
            if not lists:
                break
            if sig == last_sig:
                if down:
                    down = False     # the end of the list: the option is above where it opened
                else:
                    break
            last_sig = sig
            box = min(lists, key=lambda n: n.area)
            l, t, r, b = box.bounds
            h = b - t
            y0, y1 = (t + int(0.85 * h), t + int(0.15 * h)) if down else (t + int(0.15 * h), t + int(0.85 * h))
            if hasattr(self.executor, "scroll_page"):
                self.executor.scroll_page((l + r) // 2, y0, y1)
            else:
                self.executor.swipe((l + r) // 2, y0, (l + r) // 2, y1, 800)
            self.dirty = self.moved = True
        if hasattr(self.executor, "back"):
            self.executor.back()   # close the list
            self.dirty = self.moved = True
        return self._result(sid, FillResult("failed", f"option {option!r} not found in the list"))

    def _read_popup(self) -> bool:
        """Dump a popup (option list) without giving its rows page ids."""
        xml = self.dump()
        self.dumps += 1
        if not xml:
            return False
        try:
            self.tree = uitree.build_tree(xml, self.tree.screen_w, self.tree.screen_h)
        except Exception:
            return False
        return True

    # ---- final re-check ---------------------------------------------------------------

    def sweep(self, limit: int = 14) -> list[str]:
        """Before the run ends: every field Grok filled that is not confirmed (covered by an autofill
        popup or the keyboard, scrolled out before the check, wrong after a retry) is looked at again.
        The keyboard (and with it a popup) is dismissed, the page read again, and a field that is
        still empty or wrong is filled once more. Each field is swept once. Returns log lines."""
        self.tag = "[final]"
        self.flush()
        todo = [en for en in sorted(self.registry.entries.values(), key=lambda x: x.page_y)
                if en.kind in ("field", "select") and not en.password and not en.fixed and not en.sticky
                and en.expected is not None and not en.swept and en.status != "ok"
                and not en.gaveup][:limit]
        if not todo:
            return []
        self.log(f"{self.tag} re-checking {len(todo)} field(s) that are not confirmed: "
                 + ", ".join(f'"{en.label}"' for en in todo))
        if self.kb_up is not False:
            self.hide_keyboard()     # BACK also closes an autofill popup (Dashlane) lying over the page
        self.refresh()
        done = []
        for en in todo:
            en.swept = True
            el = self.ensure_reachable(en.sid)
            if el is None:
                en.note = en.note or "could not be scrolled into view"
                continue
            if en.kind == "select":
                r = self.select(en.sid, en.expected)
            elif uitree.value_matches(en.expected, el.value or ""):
                self._result(en.sid, FillResult("ok", "confirmed in the final check"))
                done.append(en.label)
                continue
            else:
                r = self.fill(en.sid, en.expected)
            self.flush()
            r = self.results.get(en.sid, r)
            self.log(f"{self.tag}   {en.label}: " + ("OK" if r.ok else f"still not filled — {r.note}"))
            if r.ok:
                done.append(en.label)
        self.flush()
        return done

    # ---- page scrolling -------------------------------------------------------------

    def scroll_page_down(self, fraction: float = 0.6) -> bool:
        """Check pending fields, hide the keyboard, scroll ~60% of the screen. False when nothing moved."""
        self.flush()
        if self.kb_up is not False:
            self.hide_keyboard()
        if self.dirty:
            self.refresh()
        before = (self.registry.offset, tuple(sorted((e.id, e.center[1]) for e in self.tree.elements)))
        l, t, r, b = self._viewport(True)
        dy = min(int(fraction * self.tree.screen_h), int(0.75 * (b - t)))
        off0 = self.registry.offset
        self.scroll_by(dy)
        self.last_scroll = (dy, 0)
        if not self.refresh(expected_delta=dy):
            return False
        self.last_scroll = (dy, self.registry.offset - off0)
        after = (self.registry.offset, tuple(sorted((e.id, e.center[1]) for e in self.tree.elements)))
        return after != before
