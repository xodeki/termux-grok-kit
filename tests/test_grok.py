import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from termux_grok.grok import GrokClient, GrokError, parse_json_reply
from termux_grok.ntp import parse_ntp_reply
from termux_grok import triage


class Handler(BaseHTTPRequestHandler):
    seen = {}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.seen = {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
        text = json.dumps([{"id": 1, "category": "shipping", "urgent": False, "summary": "荷物が発送されました"}])
        out = {"output": [{"type": "message", "role": "assistant",
                           "content": [{"type": "output_text", "text": "```json\n" + text + "\n```"}]}]}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class MockApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_request_shape_and_triage(self):
        c = GrokClient(api_key="test-key-not-real", base_url=self.base, model="m")
        rows = triage.triage([("shop@example.com", "発送のお知らせ", "お荷物を発送しました 123456")], c)
        self.assertEqual(rows[0]["category"], "shipping")
        self.assertEqual(Handler.seen["path"], "/v1/responses")
        self.assertEqual(Handler.seen["auth"], "Bearer test-key-not-real")
        sent = json.dumps(Handler.seen["body"], ensure_ascii=False)
        self.assertNotIn("123456", sent)

    def test_image_payload(self):
        c = GrokClient(api_key="k", base_url=self.base)
        p = c.build_payload("hi", images=[b"\x89PNG..."])
        self.assertEqual(p["input"][0]["content"][1]["type"], "input_image")
        self.assertTrue(p["input"][0]["content"][1]["image_url"].startswith("data:image/png;base64,"))

    def test_missing_key(self):
        import os
        old = os.environ.pop("XAI_API_KEY", None)
        try:
            with self.assertRaises(GrokError):
                GrokClient()
        finally:
            if old:
                os.environ["XAI_API_KEY"] = old


class Misc(unittest.TestCase):
    def test_parse_json_reply(self):
        self.assertEqual(parse_json_reply('```json\n[1,2]\n```'), [1, 2])
        self.assertEqual(parse_json_reply('[3]'), [3])

    def test_ntp_parse(self):
        import struct
        secs = 2208988800 + 1_800_000_000
        pkt = struct.pack("!12I", *([0] * 10 + [secs, 0]))
        self.assertAlmostEqual(parse_ntp_reply(pkt), 1_800_000_000.0)


if __name__ == "__main__":
    unittest.main()
