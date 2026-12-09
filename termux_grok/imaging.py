"""Shrink a screenshot before upload (smaller upload, faster vision call).

A phone screenshot is ~1080x2400 and 1-4 MB as PNG. Grok does not need that to
find a text field, so `screen do` sends a JPEG whose long edge is ~1024 px and
maps the returned coordinates back to real screen pixels.

No third-party package is required. If one of these exists it is used
(first match wins):

  1. Pillow         (in-process, fastest)  Termux: pkg install python-pillow
  2. ffmpeg         Termux: pkg install ffmpeg
  3. ImageMagick    (`magick` or `convert`)  Termux: pkg install imagemagick

With none of them the full PNG is sent (still correct, just slower).
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Callable

DEFAULT_MAX_EDGE = 1024
DEFAULT_QUALITY = 70
INSTALL_HINT = ("no image tool found, so the full PNG is uploaded (slower). "
                "Install one for faster steps: pkg install python-pillow")


@dataclass
class Prepared:
    data: bytes
    mime: str
    sent_w: int
    sent_h: int
    real_w: int
    real_h: int
    method: str = "png"

    @property
    def scaled(self) -> bool:
        return (self.sent_w, self.sent_h) != (self.real_w, self.real_h)


def target_size(w: int, h: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge at most max_edge (never upscaled), aspect kept."""
    long_edge = max(w, h)
    if max_edge <= 0 or long_edge <= max_edge:
        return w, h
    f = max_edge / long_edge
    return max(1, round(w * f)), max(1, round(h * f))


def _pillow(png: bytes, size: tuple[int, int], quality: int) -> bytes:
    from PIL import Image  # type: ignore
    im = Image.open(io.BytesIO(png))
    im.draft("RGB", size)
    im = im.convert("RGB")
    if im.size != size:
        im = im.resize(size, Image.LANCZOS if hasattr(Image, "LANCZOS") else Image.BILINEAR)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality, optimize=False)
    return out.getvalue()


def _via_files(cmd_for: Callable[[str, str], list[str]], png: bytes) -> bytes:
    with tempfile.TemporaryDirectory(prefix="termux-grok-") as d:
        src, dst = os.path.join(d, "in.png"), os.path.join(d, "out.jpg")
        with open(src, "wb") as f:
            f.write(png)
        subprocess.run(cmd_for(src, dst), check=True, capture_output=True, timeout=30)
        with open(dst, "rb") as f:
            return f.read()


def _ffmpeg(png: bytes, size: tuple[int, int], quality: int) -> bytes:
    q = max(2, min(31, round(31 - quality * 0.29)))  # JPEG quality 1-100 -> mjpeg qscale 31-2
    w, h = size
    return _via_files(lambda s, d: ["ffmpeg", "-v", "error", "-y", "-i", s, "-vf", f"scale={w}:{h}",
                                    "-q:v", str(q), "-frames:v", "1", d], png)


def _magick(binary: str):
    def run(png: bytes, size: tuple[int, int], quality: int) -> bytes:
        w, h = size
        return _via_files(lambda s, d: [binary, s, "-resize", f"{w}x{h}!", "-quality", str(quality), d], png)
    return run


def find_method() -> tuple[str, Callable[[bytes, tuple[int, int], int], bytes]] | None:
    try:
        import PIL  # noqa: F401
        return "pillow", _pillow
    except Exception:
        pass
    if shutil.which("ffmpeg"):
        return "ffmpeg", _ffmpeg
    for b in ("magick", "convert"):
        if shutil.which(b):
            return b, _magick(b)
    return None


def png_dimensions(png: bytes) -> tuple[int, int]:
    import struct
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise ValueError("not a PNG")
    return struct.unpack(">II", png[16:24])


_UNSET = object()


class Downscaler:
    """Callable PNG -> Prepared. Falls back to the original PNG on any failure."""

    def __init__(self, max_edge: int = DEFAULT_MAX_EDGE, quality: int = DEFAULT_QUALITY,
                 log: Callable[[str], None] | None = None, method=_UNSET) -> None:
        self.max_edge = max_edge
        self.quality = max(1, min(100, int(quality)))
        self.log = log or (lambda s: None)
        self._method = method  # _UNSET = not looked up yet; None = no tool available
        self.method_name = "png"
        self._hinted = False

    def _lookup(self):
        if self._method is _UNSET:
            self._method = find_method()
        return self._method

    def __call__(self, png: bytes) -> Prepared:
        w, h = png_dimensions(png)
        original = Prepared(png, "image/png", w, h, w, h, "png")
        if self.max_edge <= 0:
            return original
        m = self._lookup()
        if m is None:
            if not self._hinted:
                self._hinted = True
                self.log(INSTALL_HINT)
            return original
        name, fn = m
        size = target_size(w, h, self.max_edge)
        try:
            data = fn(png, size, self.quality)
        except Exception as e:
            if not self._hinted:
                self._hinted = True
                self.log(f"image downscale via {name} failed ({e}); uploading the full PNG")
            return original
        if not data.startswith(b"\xff\xd8"):
            return original
        self.method_name = name
        return Prepared(data, "image/jpeg", size[0], size[1], w, h, name)
