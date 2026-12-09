"""`install-share`: install the Android "Share to Termux" helper as ~/bin/termux-url-opener.

The script text lives in scripts/termux-url-opener (a test keeps the two identical).
"""
from __future__ import annotations

import os
import time
from importlib import resources

SCRIPT_REL = os.path.join("scripts", "termux-url-opener")


def script_text() -> str:
    """The helper script. Prefers the repo copy; falls back to the packaged one."""
    here = os.path.dirname(os.path.abspath(__file__))
    repo_copy = os.path.join(os.path.dirname(here), SCRIPT_REL)
    if os.path.isfile(repo_copy):
        with open(repo_copy, encoding="utf-8") as f:
            return f.read()
    return resources.files("termux_grok").joinpath("termux-url-opener").read_text(encoding="utf-8")


def install(dest_dir: str | None = None, *, now: float | None = None) -> tuple[str, str | None]:
    """Write ~/bin/termux-url-opener (mode 0755). Returns (path, backup_path_or_None).

    An existing different file is kept as termux-url-opener.bak-YYYYmmddHHMMSS.
    """
    d = os.path.expanduser(dest_dir or "~/bin")
    os.makedirs(d, exist_ok=True)
    dest = os.path.join(d, "termux-url-opener")
    text = script_text()
    backup = None
    if os.path.exists(dest):
        with open(dest, encoding="utf-8", errors="replace") as f:
            old = f.read()
        if old != text:
            stamp = time.strftime("%Y%m%d%H%M%S", time.localtime(now))
            backup = f"{dest}.bak-{stamp}"
            os.replace(dest, backup)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(dest, 0o755)
    return dest, backup
