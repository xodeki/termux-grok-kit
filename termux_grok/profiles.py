"""Local profiles for `screen do` (personal form data; never in the repo, never printed).

    ~/.config/termux-grok/profiles/<name>     one file per person, chmod 600
    ~/.config/termux-grok/profile             legacy single file (shown as "default")
    $TERMUX_GROK_PROFILE                      legacy single file path (shown as "default")

Each file is free text, one `key: value` per line. `#` lines are ignored.
Only profile *names* are ever listed or logged; file contents go only to the
Grok request body of `screen do`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from typing import Callable

from .textdecode import decode_output

PROFILES_DIR = "~/.config/termux-grok/profiles"
LEGACY_PROFILE = "~/.config/termux-grok/profile"
LEGACY_NAME = "default"
MAX_PROFILE_CHARS = 4000
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ProfileCancelled(Exception):
    """The user dismissed the profile chooser."""


def profiles_dir() -> str:
    return os.path.expanduser(os.environ.get("TERMUX_GROK_PROFILES_DIR") or PROFILES_DIR)


def legacy_path() -> str | None:
    """Legacy single-profile file ($TERMUX_GROK_PROFILE or the default path) if it exists."""
    env = os.environ.get("TERMUX_GROK_PROFILE", "").strip()
    if env:
        p = os.path.expanduser(env)
        return p if os.path.isfile(p) else None
    p = os.path.expanduser(LEGACY_PROFILE)
    return p if os.path.isfile(p) else None


def list_profiles() -> list[str]:
    """Profile names only (sorted). The legacy file appears as 'default' unless shadowed."""
    names: list[str] = []
    d = profiles_dir()
    if os.path.isdir(d):
        for n in os.listdir(d):
            if NAME_RE.match(n) and os.path.isfile(os.path.join(d, n)):
                names.append(n)
    names.sort()
    if LEGACY_NAME not in names and legacy_path():
        names.insert(0, LEGACY_NAME)
    return names


def profile_path(name: str) -> str:
    """Path of a named profile. Raises KeyError if there is none."""
    if NAME_RE.match(name or ""):
        p = os.path.join(profiles_dir(), name)
        if os.path.isfile(p):
            return p
        if name == LEGACY_NAME and legacy_path():
            return legacy_path()  # type: ignore[return-value]
    raise KeyError(name)


def read_profile_file(p: str) -> str | None:
    """Read one profile file. It must be chmod 600 (no group/other access)."""
    mode = os.stat(p).st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(
            f"profile file {p} is readable by others (mode {stat.S_IMODE(mode):04o}). Run: chmod 600 {p}"
        )
    with open(p, encoding="utf-8") as f:
        lines = [ln.rstrip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    text = "\n".join(lines)
    if len(text) > MAX_PROFILE_CHARS:
        raise SystemExit(f"profile file {p} is larger than {MAX_PROFILE_CHARS} characters; trim it")
    return text or None


def how_to_create() -> str:
    d = "~/.config/termux-grok/profiles"
    return (
        "No profile found. `screen do` needs one to fill forms. Create one file per person\n"
        "(free text, one 'key: value' per line, chmod 600):\n"
        f"  mkdir -p {d}\n"
        f"  nano {d}/taro\n"
        f"  chmod 600 {d}/taro\n"
        "Examples with fake data: profiles.example/ in the repo. List names: python -m termux_grok screen profiles\n"
        "(Use --no-profile to run without any personal data.)"
    )


def radio_dialog(names: list[str], title: str = "termux-grok: choose a profile") -> str | None:
    """Pick one name with `termux-dialog radio`. None = unavailable/failed; '' = cancelled."""
    if not shutil.which("termux-dialog"):
        return None
    try:
        r = subprocess.run(["termux-dialog", "radio", "-t", title, "-v", ",".join(names)],
                           capture_output=True, timeout=300)
        data = json.loads(decode_output(r.stdout) or "{}")
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("code") == -1:  # Android RESULT_OK
        idx = data.get("index")
        if isinstance(idx, int) and 0 <= idx < len(names):
            return names[idx]
        return None
    return ""  # dismissed / cancelled


def tty_menu(names: list[str], *, ask: Callable[[str], str] = input,
             out: Callable[[str], None] | None = None) -> str | None:
    """Numbered terminal menu. None on EOF or after 3 invalid answers."""
    out = out or (lambda s: print(s, file=sys.stderr, flush=True))
    out("Profiles:")
    for i, n in enumerate(names, 1):
        out(f"  {i}) {n}")
    for _ in range(3):
        try:
            ans = ask("Profile number: ").strip()
        except EOFError:
            return None
        if ans.isdigit() and 1 <= int(ans) <= len(names):
            return names[int(ans) - 1]
        if ans in names:
            return ans
        out("  not a valid choice")
    return None


def interactive() -> bool:
    return bool(shutil.which("termux-dialog")) or bool(getattr(sys.stdin, "isatty", lambda: False)())


def choose_profile(
    wanted: str | None = None,
    *,
    dialog: Callable[[list[str]], str | None] | None = None,
    menu: Callable[[list[str]], str | None] | None = None,
    is_interactive: Callable[[], bool] | None = None,
) -> tuple[str, str | None]:
    """Return (label, text). `wanted` is a profile name or a path to a profile file.

    * wanted given: use it (name first, then file path); error with the available names otherwise.
    * none given, exactly one profile: use it.
    * none given, several: ask (termux-dialog radio, else a numbered terminal menu).
    * no profile at all: SystemExit explaining how to create one.
    """
    dialog = dialog or radio_dialog
    menu = menu or tty_menu
    is_interactive = is_interactive or interactive
    names = list_profiles()
    if wanted:
        try:
            p = profile_path(wanted)
            return wanted, read_profile_file(p)
        except KeyError:
            pass
        ep = os.path.expanduser(wanted)
        if os.path.isfile(ep) and (os.sep in wanted or wanted.startswith(("~", "."))):
            return os.path.basename(ep), read_profile_file(ep)
        if names:
            raise SystemExit(f"profile {wanted!r} not found. Available: {', '.join(names)}")
        raise SystemExit(f"profile {wanted!r} not found.\n" + how_to_create())
    if not names:
        raise SystemExit(how_to_create())
    if len(names) == 1:
        return names[0], read_profile_file(profile_path(names[0]))
    if not is_interactive():
        raise SystemExit(
            "Several profiles exist and this is not an interactive run. Pass --profile NAME. "
            f"Available: {', '.join(names)}"
        )
    choice = dialog(names)
    if choice == "":
        raise ProfileCancelled()
    if choice is None:
        choice = menu(names)
    if not choice or choice not in names:
        raise ProfileCancelled()
    return choice, read_profile_file(profile_path(choice))


# A profile may hold ONE password for `screen do --allow-passwords`. That line is
# removed from the text sent to api.x.ai in every case; only the CLI types it.
SECRET_KEY_RE = re.compile(r"^\s*(?:password|パスワード|pass)\s*[:：=]\s*(.*?)\s*$", re.I)


def split_secrets(text: str | None) -> tuple[str | None, dict]:
    """(text without secret lines, {"password": value}). Never returns the secret in the text."""
    if not text:
        return text, {}
    keep, secrets = [], {}
    for ln in text.splitlines():
        m = SECRET_KEY_RE.match(ln)
        if m:
            if m.group(1):
                secrets["password"] = m.group(1)
            continue
        keep.append(ln)
    return ("\n".join(keep) or None), secrets


# --------------------------------------------------------------------------
# Japanese address split: many forms ask 都道府県 (a dropdown), 市区町村 and それ以降の住所
# separately. Grok guessed the split and sometimes got it wrong, so the CLI does it.
# --------------------------------------------------------------------------

ADDRESS_KEY_RE = re.compile(r"^\s*(?:住所|address)\s*[:：=]\s*(.+?)\s*$", re.I)
PART_KEYS_RE = re.compile(r"^\s*(?:都道府県|prefecture|市区町村|city)\s*[:：=]", re.I | re.M)
PREF_RE = re.compile(r"^(東京都|北海道|(?:京都|大阪)府|.{2,3}?県)")
CITY_RE = re.compile(r"^(.+?郡.+?[町村]|.+?市.{1,4}?区(?=[^区]|$)|.+?[市区町村])")


def address_parts(address: str) -> tuple[str, str, str] | None:
    """'東京都千代田区千代田1-1' -> ('東京都', '千代田区', '千代田1-1'); None when it is not a
    Japanese address starting with a prefecture."""
    a = re.sub(r"^\s*〒?\s*\d{3}-?\d{4}\s*", "", (address or "").strip())
    m = PREF_RE.match(a)
    if not m:
        return None
    pref, rest = m.group(1), a[m.end():].lstrip()
    c = CITY_RE.match(rest)
    if not c:
        return pref, "", rest
    city = c.group(1)
    # a ward of a designated city (札幌市中央区) only when what follows looks like a ward name
    if "市" in city[:-1] and city.endswith("区"):
        head = city[:city.index("市") + 1]
        if not re.fullmatch(r".{1,4}区", city[len(head):]):
            city = head
    return pref, city, rest[len(city):].lstrip()


def address_lines(profile: str | None) -> str | None:
    """Extra profile lines with the split address, unless the profile already has them."""
    if not profile or PART_KEYS_RE.search(profile):
        return None
    for ln in profile.splitlines():
        m = ADDRESS_KEY_RE.match(ln)
        if m:
            parts = address_parts(m.group(1))
            if parts and parts[1]:
                pref, city, rest = parts
                return (f"都道府県 (prefecture): {pref}\n市区町村 (city): {city}\n"
                        f"それ以降の住所 (rest of the address): {rest}")
    return None
