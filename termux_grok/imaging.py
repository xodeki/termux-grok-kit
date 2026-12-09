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

`screen do` captures with `screencap` WITHOUT -p (raw pixels, no PNG encoding on
the phone, which is what made a capture take seconds). A RawFrame is turned into
a JPEG directly by Pillow/ffmpeg, or into a PNG here with zlib level 1.
"""
from __future__ import annotations

import io
import os
import struct
import zlib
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


@dataclass
class RawFrame:
    """Pixels from `screencap` without -p: width x height, 4 bytes per pixel."""
    width: int
    height: int
    data: bytes
    fmt: str = "RGBA"   # RGBA | RGBX | BGRA

    def rgba(self) -> bytes:
        """Pixel bytes in RGBA order (alpha forced opaque for RGBX)."""
        if self.fmt == "BGRA":
            b = bytearray(self.data)
            b[0::4], b[2::4] = self.data[2::4], self.data[0::4]
            return bytes(b)
        if self.fmt == "RGBX":
            b = bytearray(self.data)
            b[3::4] = b"\xff" * (len(b) // 4)
            return bytes(b)
        return self.data


# Android PixelFormat / HAL formats that screencap may report, all 4 bytes per pixel.
_RAW_FORMATS = {1: "RGBA", 2: "RGBX", 5: "BGRA"}


def parse_raw_screencap(buf: bytes) -> RawFrame:
    """Parse `screencap` raw output: u32 width, height, format [, dataspace (Android 12+)] + pixels."""
    if len(buf) < 16:
        raise ValueError("raw screencap output is too short")
    w, h, f = struct.unpack("<III", buf[:12])
    if not (0 < w <= 10000 and 0 < h <= 10000):
        raise ValueError(f"raw screencap has an implausible size {w}x{h}")
    fmt = _RAW_FORMATS.get(f)
    if fmt is None:
        raise ValueError(f"raw screencap pixel format {f} is not supported")
    need = w * h * 4
    for header in (16, 12):
        if len(buf) >= header + need and len(buf) - header - need < 64:
            return RawFrame(w, h, bytes(buf[header:header + need]), fmt)
    raise ValueError(f"raw screencap size mismatch ({len(buf)} bytes for {w}x{h})")


def raw_to_png(frame: RawFrame, level: int = 1) -> bytes:
    """Encode a RawFrame as an RGBA PNG (stdlib only; zlib level 1 keeps it fast)."""
    w, h = frame.width, frame.height
    px = frame.rgba()
    stride = w * 4
    rows = b"".join(b"\x00" + px[i:i + stride] for i in range(0, stride * h, stride))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(rows, level))
            + chunk(b"IEND", b""))


def frame_size(img) -> tuple[int, int]:
    if isinstance(img, RawFrame):
        return img.width, img.height
    return png_dimensions(img)


def as_png(img) -> bytes:
    return raw_to_png(img) if isinstance(img, RawFrame) else img


def target_size(w: int, h: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge at most max_edge (never upscaled), aspect kept."""
    long_edge = max(w, h)
    if max_edge <= 0 or long_edge <= max_edge:
        return w, h
    f = max_edge / long_edge
    return max(1, round(w * f)), max(1, round(h * f))


def _pillow(png, size: tuple[int, int], quality: int) -> bytes:
    from PIL import Image  # type: ignore
    if isinstance(png, RawFrame):
        im = Image.frombuffer("RGBA", (png.width, png.height), png.data, "raw", png.fmt, 0, 1)
    else:
        im = Image.open(io.BytesIO(png))
        im.draft("RGB", size)
    im = im.convert("RGB")
    if im.size != size:
        im = im.resize(size, Image.LANCZOS if hasattr(Image, "LANCZOS") else Image.BILINEAR)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality, optimize=False)
    return out.getvalue()


def _via_files(cmd_for: Callable[[str, str], list[str]], png) -> bytes:
    png = as_png(png)
    with tempfile.TemporaryDirectory(prefix="termux-grok-") as d:
        src, dst = os.path.join(d, "in.png"), os.path.join(d, "out.jpg")
        with open(src, "wb") as f:
            f.write(png)
        subprocess.run(cmd_for(src, dst), check=True, capture_output=True, timeout=30)
        with open(dst, "rb") as f:
            return f.read()


def _ffmpeg(png, size: tuple[int, int], quality: int) -> bytes:
    q = max(2, min(31, round(31 - quality * 0.29)))  # JPEG quality 1-100 -> mjpeg qscale 31-2
    w, h = size
    if isinstance(png, RawFrame):
        pix = {"RGBA": "rgba", "RGBX": "rgb0", "BGRA": "bgra"}[png.fmt]
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", pix,
                            "-s", f"{png.width}x{png.height}", "-i", "-", "-vf", f"scale={w}:{h}",
                            "-q:v", str(q), "-frames:v", "1", "-f", "mjpeg", "-"],
                           input=png.data, capture_output=True, check=True, timeout=30)
        return r.stdout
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
    """Callable (PNG bytes or RawFrame) -> Prepared. Falls back to a PNG on any failure."""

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

    def __call__(self, png) -> Prepared:
        w, h = frame_size(png)

        def original() -> Prepared:
            return Prepared(as_png(png), "image/png", w, h, w, h, "png")

        if self.max_edge <= 0:
            return original()
        m = self._lookup()
        if m is None:
            if not self._hinted:
                self._hinted = True
                self.log(INSTALL_HINT)
            return original()
        name, fn = m
        size = target_size(w, h, self.max_edge)
        try:
            data = fn(png, size, self.quality)
        except Exception as e:
            if not self._hinted:
                self._hinted = True
                self.log(f"image downscale via {name} failed ({e}); uploading the full PNG")
            return original()
        if not data.startswith(b"\xff\xd8"):
            return original()
        self.method_name = name
        return Prepared(data, "image/jpeg", size[0], size[1], w, h, name)
