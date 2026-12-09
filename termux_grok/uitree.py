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

from .textdecode import decode_output
from dataclasses import dataclass, field

MAX_FIELDS = 40
MAX_BUTTONS = 30
MAX_LABEL = 60

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
PASSWORD_LABEL_RE = re.compile(r"password|passcode|passwort|パスワード|暗証番号|ﾊﾟｽﾜｰﾄﾞ", re.I)
# a label like メールアドレス / E-mail / メール確認 is never a password field, whatever else is on the page
EMAIL_LABEL_RE = re.compile(r"メール|ﾒｰﾙ|e-?mail|mail", re.I)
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
    if start < 0:
        raise UiTreeError("no <hierarchy> in the UI dump")
    if end < 0 or end < start:
        return text[start:]   # cut off before the end: keep what arrived (tolerant scan)
    return text[start:end + len("</hierarchy>")]


# XML 1.0 allowed characters: #x9 #xA #xD #x20-#xD7FF #xE000-#xFFFD #x10000-#x10FFFF
_XML_ILLEGAL_RE = re.compile("[^\u0009\u000A\u000D\u0020-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos);|#[0-9]+;|#x[0-9A-Fa-f]+;)")
_TAG_NAME_RE = re.compile(r"</?([A-Za-z_][\w.:-]*)")
_ATTR_NAME_RE = re.compile(r"\s*([\w.:-]+)\s*=\s*")
_ENTITY_RE = re.compile(r"&(amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);")
_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}


def _unescape(v: str) -> str:
    def one(m: re.Match) -> str:
        e = m.group(1)
        if e in _ENTITIES:
            return _ENTITIES[e]
        try:
            cp = int(e[2:], 16) if e[1] in "xX" else int(e[1:])
            return chr(cp) if 0 <= cp <= 0x10FFFF else m.group(0)
        except ValueError:
            return m.group(0)
    return _ENTITY_RE.sub(one, v)


def _line_col(text: str, pos: int) -> str:
    line = text.count("\n", 0, pos) + 1
    col = pos - (text.rfind("\n", 0, pos) + 1) + 1
    return f"line {line}, column {col}"


def sanitize_xml(text: str) -> tuple[str, int]:
    """Make a UI dump parseable: drop XML-illegal characters, escape bare '&' and
    stray '<' inside attribute values. Returns (text, number of fixes).

    Walks the document tag by tag (tracking quotes), so '<' and '>' inside quoted
    attribute values are treated as text, and text between tags is escaped too.
    """
    fixes = 0
    cleaned = _XML_ILLEGAL_RE.sub("", text)
    fixes += len(text) - len(cleaned)
    text = cleaned
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        lt = text.find("<", i)
        if lt < 0:
            chunk = text[i:]
            c2 = _AMP_RE.sub("&amp;", chunk)
            fixes += c2 != chunk
            out.append(c2)
            break
        chunk = text[i:lt]
        c2 = _AMP_RE.sub("&amp;", chunk)
        fixes += c2 != chunk
        out.append(c2)
        if text.startswith("<!--", lt):
            end = text.find("-->", lt + 4)
            end = n if end < 0 else end + 3
            out.append(text[lt:end])
            i = end
            continue
        if text.startswith("<?", lt) or text.startswith("<!", lt):
            end = text.find(">", lt)
            end = n if end < 0 else end + 1
            out.append(text[lt:end])
            i = end
            continue
        if not _TAG_NAME_RE.match(text, lt):
            out.append("&lt;")          # a '<' in text that does not start a tag
            fixes += 1
            i = lt + 1
            continue
        # a tag: copy it, escaping '<' and bare '&' inside quoted attribute values
        j = lt + 1
        quote = ""
        buf = ["<"]
        while j < n:
            c = text[j]
            if quote:
                if c == quote:
                    quote = ""
                    buf.append(c)
                elif c == "<":
                    buf.append("&lt;")
                    fixes += 1
                elif c == "&":
                    m = _AMP_RE.match(text, j)
                    if m:
                        buf.append("&amp;")
                        fixes += 1
                    else:
                        buf.append(c)
                else:
                    buf.append(c)
            elif c in "\"'":
                quote = c
                buf.append(c)
            elif c == ">":
                buf.append(c)
                j += 1
                break
            elif c == "<":
                buf.append("&lt;")      # stray '<' in a tag outside quotes
                fixes += 1
            else:
                buf.append(c)
            j += 1
        out.append("".join(buf))
        i = j
    return "".join(out), fixes


def _lenient_nodes(text: str) -> tuple[list[tuple[dict, int, int | None]], str]:
    """Regex-free tolerant scan: every <node ...> / </node> with its attributes.

    Returns ([(attributes, depth, parent index)], problem) where problem is "" or a
    short note such as "truncated". Broken tails are dropped.
    """
    res: list[tuple[dict, int, int | None]] = []
    stack: list[int] = []
    i, n = 0, len(text)
    problem = ""
    while True:
        lt = text.find("<", i)
        if lt < 0:
            break
        if text.startswith("</", lt):
            m = _TAG_NAME_RE.match(text, lt)
            end = text.find(">", lt)
            if end < 0:
                problem = "truncated"
                break
            if m and m.group(1) == "node" and stack:
                stack.pop()
            i = end + 1
            continue
        m = _TAG_NAME_RE.match(text, lt)
        if not m:
            i = lt + 1
            continue
        name = m.group(1)
        j = m.end()
        attrs: dict[str, str] = {}
        closed = False
        self_closed = False
        while j < n:
            c = text[j]
            if c in "\"'":
                e = text.find(c, j + 1)   # skip a quoted value as a whole ('>' may be inside)
                if e < 0:
                    problem = "truncated"
                    j = n
                    break
                j = e + 1
                continue
            if c == ">":
                closed = True
                j += 1
                break
            if c == "/" and text.startswith("/>", j):
                closed = self_closed = True
                j += 2
                break
            if c == "<":
                break                   # tag never closed: stop this tag here
            am = _ATTR_NAME_RE.match(text, j)
            if not am:
                j += 1
                continue
            k = am.end()
            if k < n and text[k] in "\"'":
                q = text[k]
                e = text.find(q, k + 1)
                if e < 0:
                    problem = "truncated"
                    j = n
                    break
                attrs[am.group(1)] = _unescape(text[k + 1:e])
                j = e + 1
            else:
                j = k
        if not closed:
            problem = problem or "unclosed tag"
            if name == "node" and not attrs:
                break
        if name == "node" and attrs and (closed or "bounds" in attrs):
            parent = stack[-1] if stack else None
            res.append((attrs, len(stack), parent))
            if not self_closed and closed:
                stack.append(len(res) - 1)
        i = j
    return res, problem


def _node_from_attrs(a: dict, depth: int, order: int, parent: "Node | None") -> Node:
    m = _BOUNDS_RE.search(a.get("bounds", ""))
    bounds = tuple(int(v) for v in m.groups()) if m else (0, 0, 0, 0)
    return Node(
        cls=a.get("class", ""), text=a.get("text", ""), desc=a.get("content-desc", ""),
        rid=a.get("resource-id", ""), hint=a.get("hint", ""), bounds=bounds,  # type: ignore[arg-type]
        clickable=_flag(a, "clickable"), focusable=_flag(a, "focusable"), focused=_flag(a, "focused"),
        password=_flag(a, "password"), enabled=a.get("enabled", "true") == "true",
        checkable=_flag(a, "checkable"), checked=_flag(a, "checked"),
        scrollable=_flag(a, "scrollable"), package=a.get("package", ""),
        depth=depth, order=order, parent=parent,
        in_webview=bool(parent is not None and (parent.in_webview or parent.is_webview)),
    )


LAST_PARSE_NOTE = ""    # how the latest dump was parsed when it was not clean XML (no page content)


def _set_note(note: str) -> None:
    global LAST_PARSE_NOTE
    LAST_PARSE_NOTE = note


def parse_dump(text: str | bytes) -> list[Node]:
    """All nodes in document (DFS) order. Raises UiTreeError.

    Accepts bytes (decoded as UTF-8, errors="replace"). Tries strict XML first,
    then XML after sanitizing (illegal characters, bare '&', stray '<'), then a
    tolerant tag scan. LAST_PARSE_NOTE records which repair was needed.
    """
    _set_note("")
    text = decode_output(text)
    part = _xml_part(text)
    try:
        root = ET.fromstring(part)
        nodes = _nodes_from_etree(root)
    except ET.ParseError as e:
        first_err = str(e)
        fixed, nfix = sanitize_xml(part)
        nodes = []
        try:
            root = ET.fromstring(fixed)
            nodes = _nodes_from_etree(root)
            _set_note(f"repaired XML ({nfix} fix(es)) after parse error at {_err_pos(first_err)}")
        except ET.ParseError:
            raw, problem = _lenient_nodes(part)
            by_index: dict[int, Node] = {}
            for k, (a, depth, parent) in enumerate(raw):
                nd = _node_from_attrs(a, depth, k, by_index.get(parent) if parent is not None else None)
                by_index[k] = nd
                if nd.parent is not None:
                    nd.parent.children.append(nd)
                nodes.append(nd)
            _set_note(f"tolerant scan ({len(nodes)} nodes{', ' + problem if problem else ''}) after "
                      f"parse error at {_err_pos(first_err)}")
    if not nodes:
        raise UiTreeError("UI dump has no nodes")
    return nodes


def _err_pos(err: str) -> str:
    m = re.search(r"line \d+, column \d+", err)
    return m.group(0) if m else "unknown position"


def _nodes_from_etree(root) -> list[Node]:
    out: list[Node] = []

    def walk(el, depth: int, parent: Node | None) -> None:
        for child in el:
            if child.tag != "node":
                continue
            n = _node_from_attrs(child.attrib, depth, len(out), parent)
            out.append(n)
            if parent is not None:
                parent.children.append(n)
            walk(child, depth + 1, n)

    walk(root, 0, None)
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
        """The node itself says password="true", or its OWN label says パスワード / password.

        v0.1.6/7 also looked at the placeholder and the resource-id, and a field kept the flag
        for good once it had been seen as one. An e-mail-like label (メールアドレス確認) is never a
        password field unless the node has the password attribute.
        """
        if self.password:
            return True
        if self.kind != "field" or EMAIL_LABEL_RE.search(self.label or ""):
            return False
        return bool(PASSWORD_LABEL_RE.search(self.label or ""))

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


def _inside(bounds: tuple, x: int, y: int) -> bool:
    return bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]


def _is_within(n: Node, anc: Node) -> bool:
    p = n.parent
    while p is not None:
        if p is anc:
            return True
        p = p.parent
    return False


REQUIRED_MARKS = ("*", "＊", "※", "必須", "required", "Required")


def _field_label(nodes: list[Node], f: Node, inputs: list[Node],
                 used: set | None = None, req: list | None = None) -> str:
    """Label for an input, by geometry (not by document order).

    v0.1.6 took the text *between the previous input and this one in the document*.
    Pages that put the <label> after its input (floating labels, CSS order) and a
    fixed header placed before the form then shifted every label down by one
    field, and a field whose label had scrolled away got the header's text.

    Now: the nearest text block directly above the input (left edge within the
    input's left half, no other input in between, at most ~2 field heights away),
    or a label on the left on the same row. Text inside any input box
    (placeholders, values) never counts. Fallbacks: content-desc, the hint /
    placeholder, the resource-id. Never a far-away heading or a header link.
    """
    own = f.desc or ""
    l, t, r, b = f.bounds
    w = max(1, r - l)
    fh = max(60, b - t)
    reach = max(200, 2 * fh)
    above, left, marks = [], [], []
    # what an input / dropdown shows (its value, e.g. 東京(23区内)) is not a label for the box below it,
    # even when the page draws that text as a separate node outside the input's own bounds
    echo = {norm_value(x.text or _descendant_text(x, 1)) for x in inputs if x.is_select or x.is_edit}
    echo.discard("")
    for n in nodes:
        if n is f or n.is_edit or n.is_select or n.is_buttonish or n.is_webview:
            continue
        if n.in_webview != f.in_webview:
            continue
        txt = n.text or n.desc
        if not txt:
            continue
        if norm_value(txt) in echo and txt.strip() not in REQUIRED_MARKS:
            continue
        if n.children and n.clickable and not (n.text or n.desc):
            continue
        nl, nt, nr, nb = n.bounds
        if nr <= nl or nb <= nt:
            continue
        cx, cy = (nl + nr) // 2, (nt + nb) // 2
        if _is_within(n, f) or any(_inside(x.bounds, cx, cy) for x in inputs):
            continue      # placeholder / value / floating text inside an input box
        if nb <= t + 8 and t - nb <= reach and nr > l and nl < r and txt.strip() in REQUIRED_MARKS:
            marks.append(n)   # "*" / 必須 badge right of the label text
        if nb <= t + 8 and t - nb <= reach and nr > l and nl < l + w // 2:
            # no other input between this text and the field
            if any(x is not f and x.bounds[1] >= nb - 4 and x.bounds[3] <= t + 4
                   and x.bounds[2] > l and x.bounds[0] < r for x in inputs):
                continue
            above.append(n)
        elif nr <= l + 8 and l - nr <= 400 and abs(cy - (t + b) // 2) <= fh // 2 + 20:
            left.append(n)
    block: list[Node] = []
    if above:
        nearest = max(above, key=lambda n: (n.bounds[3], n.bounds[1]))
        if left and t - nearest.bounds[3] > fh // 2:
            above = []
        else:
            gap = max(24, fh // 4)
            top = nearest.bounds[1]
            block = [nearest]
            for n in sorted(above, key=lambda n: -n.bounds[3]):
                if n is nearest:
                    continue
                if n.bounds[3] >= top - gap:
                    block.append(n)
                    top = min(top, n.bounds[1])
    if not block and left:
        nearest = max(left, key=lambda n: n.bounds[2])
        cy0 = (nearest.bounds[1] + nearest.bounds[3]) // 2
        block = [n for n in left if abs((n.bounds[1] + n.bounds[3]) // 2 - cy0) <= fh // 2]
    block.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
    for m in marks:
        if m not in block and any(m.bounds[1] < x.bounds[3] and x.bounds[1] < m.bounds[3]
                                  and 0 <= m.bounds[0] - x.bounds[2] <= 200 for x in block):
            if req is not None:
                req.append(True)
            if used is not None:
                used.add(m.order)
    texts = []
    for n in block:
        tx = (n.text or n.desc).strip()
        if tx.endswith(("*", "＊", "必須")) or tx.lower() in ("*", "＊", "必須", "required"):
            if req is not None:
                req.append(True)
        if used is not None:
            used.add(n.order)
        if _is_noise(tx):
            continue
        texts.append(_clean(tx.rstrip("*＊").strip() or tx, 40))
    texts = texts[:2]
    if own:
        label = own
    elif f.hint and not f.in_webview:
        label = f.hint
    else:
        label = " / ".join(texts) or f.hint or _descendant_text(f, 1)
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

    fields: list[Element] = []
    label_nodes: set = set()
    inputs = [n for n in nodes if (n.is_edit or n.is_select) and n.area > 0]
    for n in nodes:
        if not (n.is_edit or n.is_select):
            continue
        if n.area <= 0 or not n.enabled or n.rid.split("/")[-1] in _BROWSER_CHROME_IDS:
            continue
        req: list = []
        label = _field_label(nodes, n, inputs, label_nodes, req)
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
