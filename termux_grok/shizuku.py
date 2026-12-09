"""Thin wrapper around Shizuku's `rish` shell (https://shizuku.rikka.app/).

`rish` lets Termux run commands with ADB-level privileges on the same device
(for example `input keyevent`, `screencap`) without a PC. It must be set up
first (see README). Everything here degrades gracefully if rish is missing.

Screenshots are never read as raw binary from rish stdout (a PTY can turn LF
into CRLF, or truncate a multi-MB stream). Preferred path: rish writes a PNG
under /sdcard/Download and Termux reads the file directly. If that folder is
not readable, the file is written to /data/local/tmp and pulled as chunked
base64 (one modest chunk per rish call). Temp files are always deleted.
"""
from __future__ import annotations

import base64
import errno
import os
import re

from .textdecode import decode_output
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
SDCARD_DIRS = ("/sdcard/Download", "/storage/emulated/0/Download")
# Raw PNG bytes per rish call when falling back to base64 (keeps PTY output small).
B64_CHUNK = 256 * 1024
STORAGE_HINT = (
    "run termux-setup-storage once so Termux can read /sdcard/Download, then retry"
)

_CAPTURE_SCRIPT = (
    "f={path}; "
    'screencap -p "$f"; st=$?; '
    'if [ "$st" -eq 0 ] && [ -s "$f" ]; then '
    "if command -v base64 >/dev/null 2>&1; then base64 \"$f\"; "
    "else echo {marker}; fi; "
    "fi; "
    'rm -f "$f"; '
    "exit $st"
)

_SDCARD_WRITE_SCRIPT = (
    "f={path}; "
    'screencap -p "$f"; st=$?; '
    'if [ "$st" -ne 0 ] || [ ! -s "$f" ]; then exit ${{st:-1}}; fi; exit 0'
)

# Leave the PNG in place and print its size so Python can pull it in chunks.
_SIZE_SCRIPT = (
    "f={path}; "
    'screencap -p "$f"; st=$?; '
    'if [ "$st" -eq 0 ] && [ -s "$f" ]; then '
    "if command -v base64 >/dev/null 2>&1; then wc -c < \"$f\"; "
    "else echo {marker}; rm -f \"$f\"; fi; "
    'else rm -f "$f"; fi; '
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
            stderr=subprocess.STDOUT, bufsize=0,   # bytes: decoded by decode_output (never strict)
        )
        self.run("true")  # wait until the shell answers

    def run(self, cmd: str) -> str:
        assert self._p.stdin and self._p.stdout
        payload = f"{cmd}; echo {MARK}\n"
        try:
            self._p.stdin.write(payload.encode("utf-8"))   # binary pipe (normal)
        except TypeError:
            self._p.stdin.write(payload)                   # text stream (tests)
        self._p.stdin.flush()
        chunks: list[bytes] = []
        mark = MARK.encode("ascii")
        while True:
            line = self._p.stdout.readline()
            if isinstance(line, str):
                line = line.encode("utf-8", "surrogateescape")
            if not line:
                break
            if mark in line:
                before = line.split(mark, 1)[0]
                if before:
                    chunks.append(before)  # output without a trailing newline
                break
            chunks.append(line)
        return decode_output(b"".join(chunks))

    def keyevents(self, codes: list[int]) -> None:
        self.run("input keyevent " + " ".join(str(c) for c in codes))

    def type_digits(self, digits: str) -> None:
        """Type a numeric string into the focused field in one shell command.

        Digits only (already validated), so `input text` is safe and typically
        faster than a list of keyevents.
        """
        if not digits.isdigit():
            raise ValueError("digits only")
        self.run(f"input text {digits}")

    def close(self) -> None:
        try:
            if self._p.stdin:
                try:
                    self._p.stdin.write(b"exit\n")
                except TypeError:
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
    """One-shot screencap → base64 → rm (kept for tests / reference)."""
    return _CAPTURE_SCRIPT.format(path=path, marker=NO_BASE64)


def size_script(path: str = REMOTE_TMP) -> str:
    """screencap to path, print byte size, leave the file for chunked reads."""
    return _SIZE_SCRIPT.format(path=path, marker=NO_BASE64)


def chunk_script(path: str, skip: int, bs: int = B64_CHUNK) -> str:
    return f'dd if="{path}" bs={bs} skip={skip} count=1 2>/dev/null | base64'


def sdcard_write_script(path: str = SDCARD_TMP) -> str:
    return _SDCARD_WRITE_SCRIPT.format(path=path)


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
    stdout = decode_output(r.stdout)
    if r.returncode != 0:
        err = decode_output(r.stderr)
        raise RuntimeError(
            f"screencap via rish failed (exit {r.returncode}): {(err or stdout)[:300]}"
        )
    return stdout


def _local_paths(remote: str) -> list[str]:
    paths = [remote]
    if remote.startswith("/sdcard/"):
        paths.append("/storage/emulated/0/" + remote[len("/sdcard/"):])
    return paths


def termux_can_use_sdcard() -> bool:
    """True when Termux can read/write the public Download folder."""
    for d in SDCARD_DIRS:
        try:
            if os.path.isdir(d) and os.access(d, os.R_OK | os.W_OK):
                return True
        except OSError:
            continue
    return False


def is_permission_error(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM):
        return True
    msg = str(exc).lower()
    return "permission denied" in msg or "eacces" in msg


def storage_error(exc: BaseException, path: str = SDCARD_TMP) -> RuntimeError:
    return RuntimeError(
        f"Could not read {path} ({exc}). Permission denied — {STORAGE_HINT}."
    )


def read_local_copy(path: str) -> bytes:
    last_err: Exception | None = None
    for pth in _local_paths(path):
        try:
            with open(pth, "rb") as f:
                return f.read()
        except OSError as e:
            last_err = e
    if last_err is not None and is_permission_error(last_err):
        raise storage_error(last_err, path)
    raise RuntimeError(
        f"Could not read {path} ({last_err}). "
        f"If this is the /sdcard path, {STORAGE_HINT}."
    )


def _cleanup(run, path: str, timeout: float) -> None:
    try:
        run(f'rm -f "{path}"', timeout=min(10.0, timeout))
    except Exception:
        pass


def _as_text(out) -> str:
    return decode_output(out)


def _parse_size(text: str) -> int:
    m = re.search(r"(\d+)", text)
    if not m:
        raise ValueError("could not parse screenshot size from rish output")
    return int(m.group(1))


def _png_decode_failed(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(
        s in msg
        for s in ("iend", "signature", "valid png", "base64", "incomplete", "no base64", "screenshot size")
    )


def _screencap_from_sdcard(run, read_file, timeout: float) -> bytes:
    try:
        run(sdcard_write_script(), timeout)
        try:
            data = read_file(SDCARD_TMP)
        except Exception as e:
            if is_permission_error(e):
                raise storage_error(e) from e
            if isinstance(e, RuntimeError) and "termux-setup-storage" in str(e):
                raise
            raise
        return finalize_png(data)
    finally:
        _cleanup(run, SDCARD_TMP, timeout)


def _screencap_via_chunked_base64(run, timeout: float) -> bytes | None:
    """Pull /data/local/tmp PNG as several small base64 rish calls. None if no base64."""
    out = run(size_script(REMOTE_TMP), timeout)
    text = _as_text(out)
    if NO_BASE64 in text:
        return None
    size = _parse_size(text)
    if size <= 0:
        raise ValueError("screenshot file was empty")
    nchunks = max(1, (size + B64_CHUNK - 1) // B64_CHUNK)
    parts: list[str] = []
    for i in range(nchunks):
        parts.append(_as_text(run(chunk_script(REMOTE_TMP, i), timeout)))
    return finalize_png(decode_base64_payload("".join(parts)))


def screencap_png(
    timeout: float = 30.0,
    *,
    run=None,
    read_file=None,
    sdcard_usable=None,
) -> bytes:
    """Capture the screen as PNG bytes via rish (needs Shizuku).

    Preferred route: write the PNG to /sdcard/Download and read it as a file
    (no PTY, no size cap). If Termux cannot use that folder, write to
    /data/local/tmp and transfer chunked base64. If that payload is truncated
    or invalid, fall back to the sdcard route and mention termux-setup-storage
    on a permission error. Temp files are always deleted.
    """
    run = run or rish_output
    read_file = read_file or read_local_copy
    if sdcard_usable is None:
        sdcard_usable = termux_can_use_sdcard
    prefer = sdcard_usable() if callable(sdcard_usable) else bool(sdcard_usable)

    try:
        if prefer:
            return _screencap_from_sdcard(run, read_file, timeout)

        try:
            got = _screencap_via_chunked_base64(run, timeout)
        except (ValueError, RuntimeError) as e:
            if not _png_decode_failed(e):
                raise
            # Truncated / invalid PTY transfer: try sdcard next.
            try:
                return _screencap_from_sdcard(run, read_file, timeout)
            except Exception as e2:
                if is_permission_error(e2) or "termux-setup-storage" in str(e2):
                    raise
                raise RuntimeError(
                    f"{e}  Also failed to read {SDCARD_TMP} ({e2}). {STORAGE_HINT}."
                ) from e2
        if got is None:
            # no base64 binary on the device
            return _screencap_from_sdcard(run, read_file, timeout)
        return got
    finally:
        _cleanup(run, REMOTE_TMP, timeout)
