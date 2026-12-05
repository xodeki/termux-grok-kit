import base64
import errno
import os
import struct
import tempfile
import unittest
import zlib

from termux_grok import shizuku as S


def make_png(rgb=(255, 0, 0)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" + bytes(rgb))
    return S.PNG_SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


VALID = make_png()


def crlf_mode_a(data: bytes) -> bytes:
    """Every LF becomes CRLF, including the LF already in the signature CRLF."""
    return data.replace(b"\n", b"\r\n")


def crlf_mode_b(data: bytes) -> bytes:
    """Only bare LFs are expanded (CRLF in the signature is left alone)."""
    out = bytearray()
    for i, b in enumerate(data):
        if b == 0x0A and (i == 0 or data[i - 1] != 0x0D):
            out.extend(b"\r\n")
        else:
            out.append(b)
    return bytes(out)


class FakeRun:
    def __init__(self, replies):
        # replies: list of stdout strings (or Exception / (returncode, text))
        self.replies = list(replies)
        self.calls = []

    def __call__(self, script, timeout=None):
        self.calls.append(script)
        if not self.replies:
            return ""
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class PngHelpers(unittest.TestCase):
    def test_valid_mini_png(self):
        self.assertTrue(S.is_valid_png(VALID))
        self.assertIsNone(S.png_problem(VALID))
        self.assertEqual(S.finalize_png(VALID), VALID)

    def test_missing_signature(self):
        with self.assertRaises(RuntimeError) as ctx:
            S.finalize_png(b"not a png")
        self.assertIn("missing PNG signature", str(ctx.exception))

    def test_missing_iend(self):
        with self.assertRaises(RuntimeError) as ctx:
            S.finalize_png(S.PNG_SIG + b"\x00\x00incomplete")
        self.assertIn("IEND", str(ctx.exception))

    def test_repair_mode_a(self):
        damaged = crlf_mode_a(VALID)
        self.assertFalse(S.is_valid_png(damaged))
        self.assertTrue(damaged.startswith(b"\x89PNG\r\r\n\x1a\r\n"))
        self.assertEqual(S.finalize_png(damaged), VALID)

    def test_repair_mode_b(self):
        damaged = crlf_mode_b(VALID)
        self.assertFalse(S.is_valid_png(damaged))
        self.assertTrue(damaged.startswith(b"\x89PNG\r\n\x1a\r\n"))
        self.assertEqual(S.finalize_png(damaged), VALID)


class Base64Transfer(unittest.TestCase):
    def test_decode_plain(self):
        self.assertEqual(S.decode_base64_payload(base64.b64encode(VALID).decode()), VALID)

    def test_decode_strips_whitespace_and_cr(self):
        b64 = base64.b64encode(VALID).decode()
        wrapped = "\r\n".join(b64[i:i + 16] for i in range(0, len(b64), 16)) + "\r\n"
        self.assertEqual(S.decode_base64_payload(wrapped), VALID)

    def test_decode_strips_pty_noise(self):
        b64 = base64.b64encode(VALID).decode()
        noisy = f"warning: rish\r\n{b64}\n"
        self.assertEqual(S.decode_base64_payload(noisy), VALID)

    def test_screencap_via_base64(self):
        wrapped = base64.encodebytes(VALID).decode()  # line-wrapped + newline
        runner = FakeRun([f"{len(VALID)}\n", wrapped, ""])
        out = S.screencap_png(run=runner, sdcard_usable=lambda: False)
        self.assertEqual(out, VALID)
        self.assertIn(S.REMOTE_TMP, runner.calls[0])
        self.assertIn("wc -c", runner.calls[0])
        self.assertTrue(any("base64" in c for c in runner.calls))
        self.assertTrue(any('rm -f "' + S.REMOTE_TMP in c for c in runner.calls))

    def test_screencap_base64_with_crlf_lines(self):
        b64 = base64.b64encode(VALID).decode()
        crlf = "\r\n".join(b64[i:i + 20] for i in range(0, len(b64), 20)) + "\r\n"
        out = S.screencap_png(run=FakeRun([f"{len(VALID)}\n", crlf, ""]),
                                 sdcard_usable=lambda: False)
        self.assertEqual(out, VALID)

    def test_screencap_repairs_crlf_payload(self):
        damaged = crlf_mode_a(VALID)
        payload = base64.b64encode(damaged).decode()
        out = S.screencap_png(run=FakeRun([f"{len(damaged)}\n", payload, ""]),
                                 sdcard_usable=lambda: False)
        self.assertEqual(out, VALID)

    def test_fallback_when_base64_missing(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "shot.png")
            with open(path, "wb") as f:
                f.write(VALID)

            def read_file(remote):
                self.assertEqual(remote, S.SDCARD_TMP)
                with open(path, "rb") as f:
                    return f.read()

            runner = FakeRun([S.NO_BASE64 + "\n", "wrote", "", ""])
            out = S.screencap_png(run=runner, read_file=read_file, sdcard_usable=lambda: False)
            self.assertEqual(out, VALID)
            # first call was /data/local/tmp; second writes to sdcard; then both cleaned up
            self.assertIn(S.REMOTE_TMP, runner.calls[0])
            self.assertIn(S.SDCARD_TMP, runner.calls[1])
            self.assertTrue(any(S.SDCARD_TMP in c and "rm -f" in c for c in runner.calls))
            self.assertTrue(any(S.REMOTE_TMP in c and "rm -f" in c for c in runner.calls))

    def test_invalid_payload_error(self):
        def missing(_remote):
            raise FileNotFoundError("no sdcard file")
        with self.assertRaises(RuntimeError) as ctx:
            S.screencap_png(
                run=FakeRun(["$$$$", "", "wrote", ""]),
                read_file=missing,
                sdcard_usable=lambda: False,
            )
        msg = str(ctx.exception).lower()
        self.assertTrue("valid png" in msg or "size" in msg or "sdcard" in msg or "screenshot" in msg)


    def test_prefers_sdcard_when_readable(self):
        runner = FakeRun(["wrote", ""])
        out = S.screencap_png(
            run=runner,
            read_file=lambda remote: VALID,
            sdcard_usable=lambda: True,
        )
        self.assertEqual(out, VALID)
        self.assertIn(S.SDCARD_TMP, runner.calls[0])
        self.assertIn("screencap -p", runner.calls[0])
        self.assertTrue(any("rm -f" in c and S.SDCARD_TMP in c for c in runner.calls))
        # did not go through the /data/local/tmp base64 path first
        self.assertFalse(any(S.REMOTE_TMP in c and "wc -c" in c for c in runner.calls))

    def test_truncated_base64_falls_back_to_sdcard(self):
        # Signature present, IEND missing — the real-phone PTY truncation case.
        truncated = VALID.split(b"IEND")[0]
        self.assertFalse(S.is_valid_png(truncated))
        payload = base64.b64encode(truncated).decode()
        runner = FakeRun([f"{len(truncated)}\n", payload, "wrote", "", ""])
        calls = {"n": 0}

        def read_file(remote):
            calls["n"] += 1
            self.assertEqual(remote, S.SDCARD_TMP)
            return VALID

        out = S.screencap_png(
            run=runner, read_file=read_file, sdcard_usable=lambda: False,
        )
        self.assertEqual(out, VALID)
        self.assertEqual(calls["n"], 1)
        self.assertTrue(any(S.SDCARD_TMP in c and "screencap" in c for c in runner.calls))
        self.assertTrue(any("rm -f" in c and S.SDCARD_TMP in c for c in runner.calls))

    def test_sdcard_permission_mentions_setup_storage(self):
        def denied(_remote):
            raise PermissionError("Permission denied: /sdcard/Download/termux_grok_screen.png")

        with self.assertRaises(RuntimeError) as ctx:
            S.screencap_png(
                run=FakeRun(["wrote", ""]),
                read_file=denied,
                sdcard_usable=lambda: True,
            )
        msg = str(ctx.exception)
        self.assertIn("Permission denied", msg)
        self.assertIn("termux-setup-storage", msg)

    def test_sdcard_oserror_permission_mentions_setup_storage(self):
        def denied(_remote):
            raise OSError(errno.EACCES, "Permission denied")

        with self.assertRaises(RuntimeError) as ctx:
            S.screencap_png(
                run=FakeRun(["wrote", ""]),
                read_file=denied,
                sdcard_usable=lambda: True,
            )
        self.assertIn("termux-setup-storage", str(ctx.exception))
        self.assertIn("Permission denied", str(ctx.exception))

    def test_capture_script_always_deletes(self):
        script = S.capture_script()
        # rm comes after base64 / the missing-binary marker, and is not gated on success
        self.assertLess(script.index("base64"), script.index('rm -f "$f"'))
        self.assertLess(script.index(S.NO_BASE64), script.index('rm -f "$f"'))
        self.assertIn(S.REMOTE_TMP, script)



class TypeDigits(unittest.TestCase):
    def test_type_digits_sends_one_input_text(self):
        r = object.__new__(S.Rish)
        cmds = []
        r.run = lambda cmd: cmds.append(cmd) or ""
        r.type_digits("838119")
        self.assertEqual(cmds, ["input text 838119"])

    def test_type_digits_rejects_non_digits(self):
        r = object.__new__(S.Rish)
        r.run = lambda cmd: (_ for _ in ()).throw(AssertionError("should not run"))
        with self.assertRaises(ValueError):
            r.type_digits("83 11")
        with self.assertRaises(ValueError):
            r.type_digits("abc")


if __name__ == "__main__":
    unittest.main()
