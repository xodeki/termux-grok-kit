"""Load a `.env` file so a fresh Termux session works without `set -a && . ./.env`.

Searched in this order; the FIRST file that exists is used (they are not merged):

    $TERMUX_GROK_DIR/.env
    <the repo checkout this package is imported from>/.env      (only for a checkout, not site-packages)
    ~/termux-grok-kit/.env

* Only variables that are not set yet (and not empty in the file) are set: the real environment wins.
* A file that is readable by group or others is NOT loaded (a warning names the file and the fix).
* Values are never printed or logged; only the file path is, and only on a problem.
* TERMUX_GROK_NO_DOTENV=1 turns it off.
"""
from __future__ import annotations

import os
import re
import stat
import sys

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def candidates() -> list:
    out = []
    d = os.environ.get("TERMUX_GROK_DIR", "").strip()
    if d:
        out.append(os.path.join(os.path.expanduser(d), ".env"))
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.isfile(os.path.join(repo, "pyproject.toml")):
        out.append(os.path.join(repo, ".env"))
    out.append(os.path.join(os.path.expanduser("~"), "termux-grok-kit", ".env"))
    seen, uniq = set(), []
    for p in out:
        k = os.path.realpath(p)
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def parse(text: str) -> dict:
    """KEY=VALUE lines (optional `export `), '#' comments, single / double quotes. No expansion."""
    out = {}
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        if ln.startswith("export "):
            ln = ln[7:].lstrip()
        if "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        k, v = k.strip(), v.strip()
        if not NAME_RE.match(k):
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        else:
            v = re.split(r"\s+#", v, 1)[0].rstrip()
        out[k] = v
    return out


def load(environ=None, paths=None, warn=None) -> list:
    """Load the first existing .env into `environ` (default os.environ). Returns the NAMES set."""
    environ = os.environ if environ is None else environ
    warn = warn or (lambda s: print(s, file=sys.stderr))
    if environ.get("TERMUX_GROK_NO_DOTENV") == "1":
        return []
    for p in paths if paths is not None else candidates():
        if not os.path.isfile(p):
            continue
        try:
            mode = os.stat(p).st_mode
        except OSError:
            continue
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            warn(f"warning: {p} is readable by others (mode {stat.S_IMODE(mode):04o}); not loaded. "
                 f"Run: chmod 600 {p}")
            return []
        try:
            with open(p, encoding="utf-8") as f:
                vals = parse(f.read())
        except (OSError, UnicodeDecodeError):
            warn(f"warning: cannot read {p}; not loaded")
            return []
        names = []
        for k, v in vals.items():
            if v and k not in environ:
                environ[k] = v
                names.append(k)
        return names
    return []


def hint() -> str:
    return "put XAI_API_KEY=... in " + " or ".join(candidates()) + " (chmod 600), or export it"
