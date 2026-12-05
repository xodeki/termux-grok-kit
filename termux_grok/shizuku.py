"""Thin wrapper around Shizuku's `rish` shell (https://shizuku.rikka.app/).

`rish` lets Termux run commands with ADB-level privileges on the same device
(for example `input keyevent`, `screencap`) without a PC. It must be set up
first (see README). Everything here degrades gracefully if rish is missing.
"""
from __future__ import annotations

import shutil
import subprocess
import time

MARK = "__RISH_DONE__"
# Android KEYCODE_0 .. KEYCODE_9 are 7 .. 16.
KEYCODE_0 = 7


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


def screencap_png(timeout: float = 15.0) -> bytes:
    """Return the current screen as PNG bytes (needs rish)."""
    if not available():
        raise RuntimeError("`rish` not found. Use --image FILE instead.")
    t0 = time.time()
    r = subprocess.run(["rish", "-c", "screencap -p"], capture_output=True, timeout=timeout)
    if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
        raise RuntimeError(f"screencap failed (code {r.returncode}, {time.time() - t0:.1f}s): "
                           f"{r.stderr[:200]!r}")
    return r.stdout
