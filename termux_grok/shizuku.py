"""Thin wrapper around Shizuku's `rish` shell (https://shizuku.rikka.app/).

`rish` lets Termux run commands with ADB-level privileges on the same device
(for example `input keyevent`, `screencap`) without a PC. It must be set up
first (see README). Everything here degrades gracefully if rish is missing.

Screenshots are never read as raw binary from rish stdout (a PTY can turn LF
into CRLF and corrupt the PNG). They are written to a temp file, transferred
as base64 text, then deleted.
"""
from __future__ import annotations

import base64
import re
import shutil
import subprocess

MARK = "__RISH_DONE__"
# Android KEYCODE_0 .. KEYCODE_9 are 7 .. 16.
KEYCODE_0 = 7

PNG_SIG = b"\x89PNG\r\n\x1a\n"
PNG_IEND = b"\x00\x00\x00\x00IEND\xaeB`\x82"
NO_BASE64 = "__NO_BASE64__"

REMOTE_TMP = "/data/local/tmp/termux_grok_screen.png"
SDCARD_TMP = "/sdcard/Download/termux_grok_screen.png"

_CAPTURE_SCRIPT = (
    "f={path}; "
    'screencap -p "$f"; st=$?; '
    'if [ "$st" -eq 0 ] && [ -s "$f" ]; then '
    "if command -v base64 >/dev/null 2>&1; then base64 \"$f\"; "
    f"else echo {NO_BASE64}; fi; "
    "fi; "
    'rm -f "$f"; '
    "exit $st"
)


def available() -> bool:
    return shutil.which("rish") is not None


class Rish:
    """A persistent `rish` shell (avoids ~0.5 s start-up cost per command)."""

    def __init__(self) -> None:
        if not available():
            raise RuntimeError("`rish` not found. Install Shizuku + rish in Termux (see README).")
        self._p = subprocess.Popen(
            ["rish"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        self.run("true")  # wait until the shell answers

    def run(self, cmd: str) -> str:
        assert self._p.stdin and self._p.stdout
        self._p.stdin.write(f"{cmd}; echo {MARK}\n")
        self._p.stdin.flush()
        out = []
        while True:
            line = self._p.stdout.readline()
            if not line or MARK in line:
                break
            out.append(line)
        return "".join(out)

    def keyevents(self, codes: list[int]) -> None:
        self.run("input keyevent " + " ".join(str(c) for c in codes))

    def type_digits(self, digits: str) -> None:
        """Type a numeric string (e.g. a one-time code) into the focused field."""
        if not digits.isdigit():
            raise ValueError("digits only")
        self.keyevents([KEYCODE_0 + int(c) for c in digits])

    def close(self) -> None:
        try:
            if self._p.stdin:
                self._p.stdin.write("exit\n")
                self._p.stdin.flush()
        except Exception:
            pass
        self._p.terminate()

    def __enter__(self) -> "Rish":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def is_valid_png(data: bytes) -> bool:
    """True if data starts with a PNG signature and contains an IEND chunk."""
    if not data.startswith(PNG_SIG):
        return False
    # Accept a little trailing junk, but IEND must actually be present.
    return PNG_IEND in data


def png_problem(data: bytes) -> str | None:
    if not data.startswith(PNG_SIG):
        return "missing PNG signature"
    if PNG_IEND not in data:
        return "incomplete PNG (missing IEND chunk)"
    return None


def decode_base64_payload(text: str | bytes) -> bytes:
    """Decode base64, ignoring whitespace / CR and non-base64 banner lines."""
    if isinstance(text, bytes):
        text = text.decode("ascii", "replace")
    lines = []
    for line in text.splitlines():
        s = "".join(line.split())  # drop spaces / tabs / leftover CR
        if not s or s == NO_BASE64:
            continue
        if re.search(r"[^A-Za-z0-9+/=]", s):
            continue  # skip rish banners, keep only pure base64 lines
        lines.append(s)
    cleaned = "".join(lines)
    if not cleaned:
        raise ValueError("no base64 data in rish output")
    pad = (-len(cleaned)) % 4
    if pad:
        cleaned += "=" * pad
    try:
        return base64.b64decode(cleaned)
    except Exception as e:
        raise ValueError(f"invalid base64 from rish: {e}") from e


def repair_crlf_png(data: bytes) -> bytes:
    """Undo LF→CRLF damage from a PTY, if present.

    Mode A: every LF became CRLF (signature starts \\x89PNG\\r\\r\\n...).
    Mode B: only bare LFs were expanded (signature \\x89PNG\\r\\n\\x1a\\r\\n).
    """
    if data.startswith(b"\x89PNG\r\r\n\x1a\r\n"):
        return data.replace(b"\r\n", b"\n")
    if data.startswith(b"\x89PNG\r\n\x1a\r\n"):
        return PNG_SIG + data[len(b"\x89PNG\r\n\x1a\r\n"):].replace(b"\r\n", b"\n")
    fixed = data.replace(b"\r\n", b"\n")
    if fixed.startswith(b"\x89PNG\n\x1a\n"):
        fixed = PNG_SIG + fixed[len(b"\x89PNG\n\x1a\n"):]
    return fixed


def finalize_png(data: bytes) -> bytes:
    """Return a validated PNG, repairing CRLF corruption as a last resort."""
    if is_valid_png(data):
        return data
    repaired = repair_crlf_png(data)
    if is_valid_png(repaired):
        return repaired
    why = png_problem(repaired) or png_problem(data) or "unrecognised data"
    raise RuntimeError(
        f"Captured screenshot is not a valid PNG ({why}). "
        "Try: python -m termux_grok screen --save shot.png --prompt '...' "
        "and inspect shot.png, or pass a file with --image."
    )


def capture_script(path: str = REMOTE_TMP) -> str:
    """Shell snippet run under rish: screencap → base64 → always rm the temp file."""
    return _CAPTURE_SCRIPT.format(path=path)


def rish_output(script: str, timeout: float = 30.0) -> str:
    if not available():
        raise RuntimeError("`rish` not found. Use --image FILE instead, or install Shizuku + rish (see README).")
    try:
        r = subprocess.run(
            ["rish", "-c", script],
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"screencap via rish timed out after {timeout:.0f}s") from e
    stdout = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else (r.stdout or "")
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace") if isinstance(r.stderr, bytes) else (r.stderr or "")
        raise RuntimeError(
            f"screencap via rish failed (exit {r.returncode}): {(err or stdout)[:300]}"
        )
    return stdout


def _local_paths(remote: str) -> list[str]:
    paths = [remote]
    if remote.startswith("/sdcard/"):
        paths.append("/storage/emulated/0/" + remote[len("/sdcard/"):])
    return paths


def read_local_copy(path: str) -> bytes:
    last_err: Exception | None = None
    for p in _local_paths(path):
        try:
            with open(p, "rb") as f:
                return f.read()
        except OSError as e:
            last_err = e
    raise RuntimeError(
        f"Could not read {path} ({last_err}). "
        "If this is the /sdcard fallback, run termux-setup-storage once and retry."
    )


def _cleanup(run, path: str, timeout: float) -> None:
    try:
        run(f'rm -f "{path}"', timeout=min(10.0, timeout))
    except Exception:
        pass


def screencap_png(
    timeout: float = 30.0,
    *,
    run=None,
    read_file=None,
) -> bytes:
    """Capture the screen as PNG bytes via rish (needs Shizuku).

    Writes the PNG to /data/local/tmp, prints base64 on stdout, then deletes
    the temp file. Termux cannot always read that path (different uid), so the
    file is transferred as text. If `base64` is missing, falls back to
    /sdcard/Download (requires termux-setup-storage) and still deletes it.
    """
    run = run or rish_output
    read_file = read_file or read_local_copy
    try:
        out = run(capture_script(REMOTE_TMP), timeout)
        text = out if isinstance(out, str) else out.decode("utf-8", "replace")
        if NO_BASE64 in text:
            write_script = (
                f'f={SDCARD_TMP}; screencap -p "$f"; st=$?; '
                'if [ "$st" -ne 0 ] || [ ! -s "$f" ]; then exit ${st:-1}; fi; exit 0'
            )
            try:
                run(write_script, timeout)
                return finalize_png(read_file(SDCARD_TMP))
            finally:
                _cleanup(run, SDCARD_TMP, timeout)
        try:
            return finalize_png(decode_base64_payload(text))
        except ValueError as e:
            raise RuntimeError(
                f"Captured screenshot is not a valid PNG ({e}). "
                "Try --save shot.png or --image FILE."
            ) from e
    finally:
        _cleanup(run, REMOTE_TMP, timeout)
