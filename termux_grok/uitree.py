"""Read the Android UI tree (`uiautomator dump`) and turn it into numbered elements.

Why: a vision model guessing pixel coordinates taps labels instead of input
boxes, so focus stays in the previous field and text lands in the wrong place.
The accessibility tree has the exact bounds of every input (including form
fields inside a browser WebView), so Grok picks an element *id* and the CLI
taps the centre of that element's bounds.

Only stdlib (xml.etree). Everything in the dump is screen content and is
therefore untrusted data: labels are shortened, flattened and quoted.
"""
from __future__ import annotations

import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

MAX_FIELDS = 40
MAX_BUTTONS = 30
MAX_LABEL = 60

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
PASSWORD_LABEL_RE = re.compile(r"password|passcode|passwort|パスワード|暗証番号|ﾊﾟｽﾜｰﾄﾞ", re.I)
_EDIT_HINTS = ("edittext", "autocompletetextview", "searchview$searchautocomplete")
# Browser chrome, not page content: the address bar is an EditText too.
_BROWSER_CHROME_IDS = ("url_bar", "search_box_text", "omnibox", "mozac_browser_toolbar_url_view",
                       "url_field", "location_bar_edit_text")
_NOISE = {"*", "＊", "必須", "required", "任意", "optional", ":", "："}


class UiTreeError(ValueError):
    pass


@dataclass
class Node:
    cls: str
    text: str
    desc: str
    rid: str
    hint: str
    bounds: tuple[int, int, int, int]
    clickable: bool
    focusable: bool
    focused: bool
    password: bool
    enabled: bool
    checkable: bool
    checked: bool
    scrollable: bool
    package: str
    depth: int
    order: int
    children: list["Node"] = field(default_factory=list, repr=False)
    parent: "Node | None" = field(default=None, repr=False)
    in_webview: bool = False

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bounds
        return (l + r) // 2, (t + b) // 2

    @property
    def area(self) -> int:
        l, t, r, b = self.bounds
        return max(0, r - l) * max(0, b - t)

    @property
    def is_edit(self) -> bool:
        c = self.cls.lower()
        return any(h in c for h in _EDIT_HINTS) or c.endswith("edit") or ".edit" in c

    @property
    def is_select(self) -> bool:
        return "spinner" in self.cls.lower()

    @property
    def is_buttonish(self) -> bool:
        c = self.cls.lower()
        return any(k in c for k in ("button", "checkbox", "radio", "switch", "spinner", "toggle"))

    @property
    def is_webview(self) -> bool:
        return self.cls.lower().endswith("webview")


def _flag(a: dict, k: str) -> bool:
    return a.get(k, "false") == "true"


def _clean(s: str, n: int = MAX_LABEL) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _xml_part(text: str) -> str:
    """The <hierarchy> document out of `uiautomator dump` output (banners, /dev/tty notes stripped)."""
    if not text:
        raise UiTreeError("empty UI dump")
    start = text.find("<hierarchy")
    end = text.rfind("</hierarchy>")
    if start < 0 or end < 0:
        raise UiTreeError("no <hierarchy> in the UI dump")
    return text[start:end + len("</hierarchy>")]


def parse_dump(text: str) -> list[Node]:
    """All nodes in document (DFS) order. Raises UiTreeError."""
    try:
        root = ET.fromstring(_xml_part(text))
    except ET.ParseError as e:
        raise UiTreeError(f"UI dump is not valid XML ({e})") from None
    out: list[Node] = []

    def walk(el, depth: int, parent: Node | None) -> None:
        for child in el:
            if child.tag != "node":
                continue
            a = child.attrib
            m = _BOUNDS_RE.search(a.get("bounds", ""))
            bounds = tuple(int(v) for v in m.groups()) if m else (0, 0, 0, 0)
            n = Node(
                cls=a.get("class", ""), text=a.get("text", ""), desc=a.get("content-desc", ""),
                rid=a.get("resource-id", ""), hint=a.get("hint", ""), bounds=bounds,  # type: ignore[arg-type]
                clickable=_flag(a, "clickable"), focusable=_flag(a, "focusable"), focused=_flag(a, "focused"),
                password=_flag(a, "password"), enabled=a.get("enabled", "true") == "true",
                checkable=_flag(a, "checkable"), checked=_flag(a, "checked"),
                scrollable=_flag(a, "scrollable"), package=a.get("package", ""),
                depth=depth, order=len(out), parent=parent,
                in_webview=bool(parent is not None and (parent.in_webview or parent.is_webview)),
            )
            out.append(n)
            if parent is not None:
                parent.children.append(n)
            walk(child, depth + 1, n)

    walk(root, 0, None)
    if not out:
        raise UiTreeError("UI dump has no nodes")
    return out


@dataclass
class Element:
    id: int
    kind: str             # field | button | check
    label: str
    value: str
    hint: str
    rid: str
    password: bool
    bounds: tuple[int, int, int, int]
    focused: bool
    checked: bool
    key: tuple
    position: str = "visible"   # visible | above | below
    in_webview: bool = False
    required: bool = False

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bounds
        return (l + r) // 2, (t + b) // 2

    @property
    def is_password(self) -> bool:
        return self.password or bool(PASSWORD_LABEL_RE.search(f"{self.label} {self.hint} {self.rid}"))

    def describe(self) -> str:
        lab = f' "{self.label}"' if self.label else ""
        return f"#{self.id} {self.kind}{lab}"


@dataclass
class UiTree:
    nodes: list[Node]
    elements: list[Element]
    screen_w: int
    screen_h: int
    viewport: tuple[int, int, int, int]
    has_webview: bool = False

    def by_id(self, i: int) -> Element | None:
        for e in self.elements:
            if e.id == i:
                return e
        return None

    def find(self, key: tuple) -> Element | None:
        for e in self.elements:
            if e.key == key:
                return e
        return None

    def focused_field(self) -> Element | None:
        for e in self.elements:
            if e.kind == "field" and e.focused:
                return e
        return None

    @property
    def fields(self) -> list[Element]:
        """Text inputs (EditText); see inputs for selects too."""
        return [e for e in self.elements if e.kind == "field"]

    @property
    def inputs(self) -> list[Element]:
        return [e for e in self.elements if e.kind in ("field", "select")]

    @property
    def ids(self) -> set[int]:
        return {e.id for e in self.elements}

    def is_reachable(self, e: Element, keyboard_top: int | None = None, margin: int = 8) -> bool:
        """Centre inside the visible part of the app (above the keyboard when the app was resized).

        Page content must be inside the WebView's bounds; other elements inside the screen.
        `keyboard_top` (a y pixel) is an extra limit when the keyboard is up and the app
        was not resized.
        """
        x, y = e.center
        l, t, r, b = self.viewport if e.in_webview else (0, 0, self.screen_w, self.screen_h)
        if keyboard_top is not None:
            b = min(b, keyboard_top)
        return l <= x < r and t + margin <= y <= b - margin

    def looks_empty_webview(self) -> bool:
        """A WebView whose page content is not in the tree yet (common on the very first dump)."""
        for n in self.nodes:
            if n.is_webview and not n.children:
                return True
        return False


def _descendant_text(n: Node, limit: int = 3) -> str:
    parts: list[str] = []

    def walk(x: Node) -> None:
        for c in x.children:
            if len(parts) >= limit:
                return
            t = c.text or c.desc
            if t and not c.is_edit:
                parts.append(t)
            walk(c)

    walk(n)
    return " ".join(parts)


def _row_text(nodes: list[Node], n: Node) -> str:
    """Text right of a bare checkbox / radio on the same row (its label)."""
    l, t, r, b = n.bounds
    cy = (t + b) // 2
    best, dist = "", 10 ** 9
    for x in nodes:
        tx = x.text or x.desc
        if not tx or x is n or x.is_edit:
            continue
        xl, xt, xr, xb = x.bounds
        if xl >= r - 8 and xt <= cy <= xb and xl - r < dist:
            best, dist = tx, xl - r
    return best if dist < 300 else ""


def _is_noise(t: str) -> bool:
    return t.strip().lower() in _NOISE or len(t.strip()) == 0


def _field_label(nodes: list[Node], idx: int, prev_field_order: int, f: Node,
                 used: set | None = None, req: list | None = None) -> str:
    """Label for an input.

    content-desc on the node first. Native apps: the hint (that is how they label
    inputs). Web pages: the text between the previous field and this one (the
    question / <label>), the last two pieces joined, e.g. "お名前 / 例）山田 太郎".
    """
    own = f.desc or ""
    fh = max(60, f.bounds[3] - f.bounds[1])
    between = []
    for n in nodes[prev_field_order + 1: f.order]:
        # <label> elements are clickable in Chromium; only real buttons/checkboxes are skipped
        if n.is_edit or n.is_select or n.is_buttonish or n.in_webview != f.in_webview:
            continue
        if n.children and n.clickable and not (n.text or n.desc):
            continue
        t = n.text or n.desc
        if not t or n.is_webview:
            continue
        nl, nt, nr, nb = n.bounds
        above = nb <= f.bounds[1] + 8 and f.bounds[1] - nb <= 4 * fh
        left = nr <= f.bounds[0] + 8 and abs((nt + nb) // 2 - f.center[1]) <= fh
        if not (above or left):
            continue
        if _is_noise(t):
            if req is not None and t.strip().lower() in ("*", "＊", "必須", "required"):
                req.append(True)
            continue
        if t.strip().endswith(("*", "＊", "必須")) and req is not None:
            req.append(True)
        between.append((_clean(t.strip().rstrip("*＊").strip() or t, 40), nt, nb, n.order))
    # the label block: the text nearest above the field plus anything directly attached to it
    # (a description / example line), but not a heading or another field's text further up
    block = []
    if between:
        gap = max(24, fh // 4)
        block = [between[-1]]
        for c in reversed(between[:-1]):
            if c[2] >= block[0][1] - gap:
                block.insert(0, c)
            else:
                break
        block = block[:2]
        if used is not None:
            used.update(c[3] for c in block)
    if own:
        label = own
    elif f.hint and not f.in_webview:
        label = f.hint
    else:
        label = " / ".join(c[0] for c in block) or f.hint
    if not label:
        # geometric fallback: nearest text above that overlaps horizontally
        best, dist = "", 10 ** 9
        l, t, r, _ = f.bounds
        for n in nodes:
            tx = n.text or n.desc
            if not tx or n.is_edit or _is_noise(tx):
                continue
            nl, nt, nr, nb = n.bounds
            if nb <= t + 4 and nr > l and nl < r and t - nb < dist:
                best, dist = tx, t - nb
        label = best if dist < 400 else ""
    if not label and f.rid:
        label = f.rid.split("/")[-1]
    return _clean(label)


def _viewport(nodes: list[Node], w: int, h: int) -> tuple[tuple[int, int, int, int], bool]:
    webs = [n for n in nodes if n.is_webview and n.area > 0]
    base = max(webs, key=lambda n: n.area).bounds if webs else nodes[0].bounds
    l, t, r, b = base
    if r <= l or b <= t:
        l, t, r, b = 0, 0, w, h
    return (max(0, l), max(0, t), min(w, r), min(h, b)), bool(webs)


def build_tree(xml: str, screen_w: int, screen_h: int) -> UiTree:
    nodes = parse_dump(xml)
    viewport, has_web = _viewport(nodes, screen_w, screen_h)
    vl, vt, vr, vb = viewport
    elements: list[Element] = []
    label_count: dict[tuple, int] = {}

    def make_key(kind: str, rid: str, label: str) -> tuple:
        base = (kind, rid) if rid else (kind, "", label)
        k = label_count.get(base, 0)
        label_count[base] = k + 1
        return base + (k,)

    def position(n: Node) -> str:
        cy = (n.bounds[1] + n.bounds[3]) // 2
        top, bottom = (vt, vb) if n.in_webview else (0, screen_h)
        if cy < top:
            return "above"
        if cy > bottom:
            return "below"
        return "visible"

    prev = -1
    fields: list[Element] = []
    label_nodes: set = set()
    for i, n in enumerate(nodes):
        if not (n.is_edit or n.is_select):
            continue
        if n.area <= 0 or not n.enabled or n.rid.split("/")[-1] in _BROWSER_CHROME_IDS:
            prev = n.order
            continue
        req: list = []
        label = _field_label(nodes, i, prev, n, label_nodes, req)
        prev = n.order
        kind = "select" if n.is_select else "field"
        value = n.text if n.is_edit else (n.text or _descendant_text(n, 1))
        hint = _clean(n.hint)
        if value and hint and value == n.hint:
            value = ""   # some versions expose the placeholder as text when empty
        rid = n.rid.split("/")[-1] if n.rid else ""
        fields.append(Element(0, kind, label, value, hint, rid, n.password, n.bounds,
                              n.focused, False, make_key(kind, rid, label), position(n), n.in_webview,
                              bool(req)))
        if len(fields) >= MAX_FIELDS:
            break

    buttons: list[Element] = []
    seen_bounds = set()
    for n in nodes:
        if n.is_edit or n.is_select or not n.enabled or n.area <= 0:
            continue
        if not (n.clickable or n.checkable):
            continue
        if n.order in label_nodes and not n.is_buttonish:
            continue   # a field's <label>, not a button
        if n.parent is not None and n.parent.is_select:
            continue
        if n.is_webview or n.area >= 0.6 * screen_w * screen_h:
            continue
        label = _clean(n.text or n.desc or _descendant_text(n))
        if not label and n.checkable:
            label = _clean(_row_text(nodes, n))
        if not label:
            continue
        if n.bounds in seen_bounds:
            continue
        seen_bounds.add(n.bounds)
        kind = ("radio" if "radio" in n.cls.lower() else "check") if n.checkable else "button"
        rid = n.rid.split("/")[-1] if n.rid else ""
        buttons.append(Element(0, kind, label, "", "", rid, False, n.bounds, n.focused, n.checked,
                               make_key(kind, rid, label), position(n), n.in_webview))
    # visible buttons first, then the rest, capped
    buttons.sort(key=lambda e: (e.position != "visible", e.bounds[1], e.bounds[0]))
    buttons = buttons[:MAX_BUTTONS]

    merged = sorted(fields + buttons, key=lambda e: (e.bounds[1], e.bounds[0]))
    for k, e in enumerate(merged, 1):
        e.id = k
    return UiTree(nodes, merged, screen_w, screen_h, viewport, has_web)


def format_element(e: Element) -> str:
    s = f"[{e.id}] {e.kind}"
    if e.label:
        s += f' "{e.label}"'
    if e.required:
        s += " required"
    if e.kind == "select":
        s += f' value="{_clean(e.value, 40)}"' if e.value else " (nothing chosen)"
    return s


def format_elements(tree: UiTree, status: dict | None = None) -> str:
    """Numbered element list for the prompt (top to bottom). status: id -> note from the ledger."""
    lines = []
    for e in tree.elements:
        s = format_element(e)
        if e.kind == "field":
            if e.is_password:
                s += " PASSWORD"
            elif e.value:
                s += f' value="{_clean(e.value, 80)}"'
            else:
                s += " (empty)"
            if e.hint and e.hint != e.label:
                s += f' hint="{e.hint}"'
            if e.focused:
                s += " focused"
        if e.kind in ("check", "radio"):
            s += " checked" if e.checked else " unchecked"
        if e.rid:
            s += f" id={_clean(e.rid, 30)}"
        if e.position != "visible":
            s += f" ({e.position} the visible area)"
        if status and status.get(e.id):
            s += f" [{status[e.id]}]"
        lines.append(s)
    return "\n".join(lines)


def norm_value(s: str) -> str:
    return "".join(unicodedata.normalize("NFKC", s or "").split())


def value_matches(expected: str, actual: str) -> bool:
    """True when the field shows what was typed (ignoring spaces / full-width differences / phone formatting)."""
    e, a = norm_value(expected), norm_value(actual)
    if e == a:
        return True
    de, da = re.sub(r"\D", "", e), re.sub(r"\D", "", a)
    if de and de == da and len(de) >= 6 and re.fullmatch(r"[\d\-+() ]+", expected.strip() or "x"):
        return True
    return False


def masked_matches(expected: str, actual: str) -> bool | None:
    """For password fields: compare length of a masked value; None when it cannot be read."""
    if not actual:
        return None
    if set(actual) <= set("•●*·"):
        return len(actual) == len(expected)
    return actual == expected
