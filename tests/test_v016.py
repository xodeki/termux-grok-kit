"""v0.1.6: robust UI-dump parsing and decoding (bad '&', control chars, cut UTF-8, 0xd0 bytes)."""
import io
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))

from termux_grok import agent, shizuku, uitree  # noqa: E402
from termux_grok.textdecode import decode_output  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


def sig(nodes):
    return [(n.cls, n.text, n.desc, n.rid, n.bounds, n.depth, n.in_webview, n.password) for n in nodes]


REF = sig(uitree.parse_dump(fixture("ui_brave_form.xml")))


class Decoding(unittest.TestCase):
    def test_helper_replaces_bad_bytes(self):
        self.assertEqual(decode_output(b"a\xd0b"), "a\ufffdb")
        self.assertEqual(decode_output("日本".encode()[:-1]), "日\ufffd")
        self.assertEqual(decode_output(None), "")

    def test_persistent_rish_reads_bytes(self):
        r = shizuku.Rish.__new__(shizuku.Rish)
        p = type("P", (), {})()
        p.stdin = io.BytesIO()
        p.stdout = io.BytesIO(b"clip \xd0\xff text\n" + shizuku.MARK.encode() + b"\n")
        r._p = p
        self.assertEqual(r.run("termux-clipboard-get"), "clip \ufffd\ufffd text\n")
        self.assertEqual(p.stdin.getvalue(), b"termux-clipboard-get; echo " + shizuku.MARK.encode() + b"\n")

    def test_clipboard_get_with_bad_bytes(self):
        ex = agent.RishExecutor(shell=type("S", (), {"run": lambda self, c: ""})())
        fake = type("R", (), {"stdout": "メモ\xd0".encode()[:-1] + b"\xd0", "returncode": 0})()
        with patch("termux_grok.agent.subprocess.run", return_value=fake):
            ex.save_clipboard()
        self.assertTrue(ex._saved_clip.startswith("メモ"))
        self.assertIn("\ufffd", ex._saved_clip)


class Parsing(unittest.TestCase):
    def test_unescaped_ampersand(self):
        nodes = uitree.parse_dump(fixture("ui_bad_amp.xml"))
        self.assertEqual(len(nodes), len(REF))
        self.assertTrue(any("R&D &" in n.text for n in nodes))
        self.assertIn("repaired XML", uitree.LAST_PARSE_NOTE)
        self.assertIn("line 1, column", uitree.LAST_PARSE_NOTE)

    def test_control_characters(self):
        nodes = uitree.parse_dump(fixture("ui_bad_ctrl.xml"))
        self.assertEqual(len(nodes), len(REF))
        self.assertTrue(any("ab https" in n.text for n in nodes))

    def test_truncated_utf8_sequence(self):
        nodes = uitree.parse_dump(fixture("ui_bad_truncated_utf8.xml"))
        self.assertGreaterEqual(len(nodes), len(REF) - 3)
        self.assertIn("tolerant scan", uitree.LAST_PARSE_NOTE)
        self.assertEqual(sig(nodes), REF[:len(nodes)])

    def test_d0_bytes(self):
        nodes = uitree.parse_dump(fixture("ui_bad_d0.xml"))
        self.assertEqual(len(nodes), len(REF))
        self.assertTrue(any("\ufffd\ufffd https" in n.text for n in nodes))

    def test_stray_lt_in_attribute(self):
        b = fixture("ui_brave_form.xml").replace(b'text="https', b'text="a < b https', 1)
        self.assertEqual(len(uitree.parse_dump(b)), len(REF))

    def test_entities_are_not_double_escaped(self):
        fixed, n = uitree.sanitize_xml('<hierarchy><node text="&amp;&lt;&#65;&#x42;&bogus;"/></hierarchy>')
        self.assertEqual(n, 1)
        self.assertIn("&amp;&lt;&#65;&#x42;&amp;bogus;", fixed)

    def test_lenient_scan_matches_strict_parser(self):
        for f in ("ui_brave_form.xml", "ui_brave_form_keyboard.xml", "ui_native_login.xml"):
            part = uitree._xml_part(fixture(f).decode())
            raw, _ = uitree._lenient_nodes(part)
            by, out = {}, []
            for k, (a, d, p) in enumerate(raw):
                nd = uitree._node_from_attrs(a, d, k, by.get(p))
                by[k] = nd
                out.append(nd)
            self.assertEqual(sig(out), sig(uitree.parse_dump(fixture(f))), f)

    def test_note_is_cleared_for_clean_dumps(self):
        uitree.parse_dump(fixture("ui_bad_amp.xml"))
        uitree.parse_dump(fixture("ui_brave_form.xml"))
        self.assertEqual(uitree.LAST_PARSE_NOTE, "")

    def test_password_flag_survives_tolerant_scan(self):
        nodes = uitree.parse_dump(fixture("ui_bad_truncated_utf8.xml"))
        ref = uitree.parse_dump(fixture("ui_brave_form.xml"))
        self.assertEqual([n.password for n in nodes], [n.password for n in ref][:len(nodes)])


class DumpSource(unittest.TestCase):
    def make(self, sd_ok):
        class Sh:
            cmds = []

            def run(self, c):
                self.cmds.append(c)
                return "UI hierchary dumped to: x\n" + fixture("ui_bad_d0.xml").decode("utf-8", "replace")
        with patch("termux_grok.shizuku.termux_can_use_sdcard", return_value=sd_ok):
            ex = agent.RishExecutor(Sh())
        return ex, Sh

    def test_prefers_the_file_in_download(self):
        ex, Sh = self.make(True)
        with patch("termux_grok.shizuku.read_local_copy", return_value=fixture("ui_brave_form.xml")) as rd:
            xml = ex.dump_ui()
        rd.assert_called_with(agent.UI_XML_SD)
        self.assertIn(agent.UI_XML_SD, Sh.cmds[0])
        self.assertNotIn("rm -f " + agent.UI_XML_SD, Sh.cmds[0].split("uiautomator dump")[1])
        self.assertEqual(len(uitree.parse_dump(xml)), len(REF))

    def test_pipe_fallback_when_sdcard_unreadable(self):
        ex, Sh = self.make(False)
        xml = ex.dump_ui()
        self.assertIn(agent.UI_XML, Sh.cmds[0])
        self.assertIn("\ufffd\ufffd https", xml)


class RetryAndFallback(unittest.TestCase):
    def frame(self):
        import struct
        from test_agent import make_png
        return make_png()

    def run_loop(self, observe, dumps, replies):
        from test_agent import FakeClient
        logs = []
        res = agent.run_agent("フォームを入力", client=FakeClient(replies), observe=observe,
                              dump_ui=lambda: dumps.pop(0) if dumps else None, executor=None,
                              sleep=lambda s: None, log=logs.append, confirm=lambda q: False)
        return res, logs

    def test_broken_dump_is_retried_before_coordinate_fallback(self):
        import json
        frame = self.frame()
        good = fixture("ui_brave_form.xml")
        # unrecoverable garbage for the first dump (no hierarchy), good on retry
        res, logs = self.run_loop(lambda with_tree=True: (frame, "garbage"), [good],
                                  [json.dumps({"type": "done", "success": True})])
        text = "\n".join(logs)
        self.assertIn("dumping again", text)
        self.assertIn("UI tree:", text)
        self.assertNotIn("screenshot coordinates", text)

    def test_persistent_failure_is_loud(self):
        import json
        frame = self.frame()
        res, logs = self.run_loop(lambda with_tree=True: (frame, "garbage"), [],
                                  [json.dumps({"type": "done", "success": True})])
        text = "\n".join(logs) + res.message
        self.assertIn("WARNING: no usable UI tree", text)
        self.assertIn("WARNING: part of this run used screenshot coordinates", res.message)


if __name__ == "__main__":
    unittest.main()
