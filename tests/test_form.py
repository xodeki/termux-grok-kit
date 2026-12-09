"""v0.2.0 `form`: token config, bookmarklet build, schema sanitising, mapping validation, Grok
structured-output call, and the localhost server (token, CORS / Private Network Access, Host, limits)."""
import http.client
import io
import json
import os
import stat
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from urllib.parse import unquote

from termux_grok import form
from termux_grok.grok import GrokClient, GrokError

PROFILE = """名前: 山田 太郎
フリガナ: ヤマダ タロウ
メール: taro@example.com
電話: 090-1234-5678
住所: 〒100-0001 東京都千代田区千代田1-1
password: hunter2"""


def schema():
    F = [
        {"ref": "f1", "tag": "input", "type": "text", "label": "お名前", "required": True},
        {"ref": "f2", "tag": "input", "type": "text", "label": "ふりがな"},
        {"ref": "f3", "tag": "input", "type": "email", "label": "メールアドレス", "required": True},
        {"ref": "f4", "tag": "input", "type": "email", "label": "メールアドレス（確認用）"},
        {"ref": "f5", "tag": "input", "type": "text", "label": "郵便番号", "maxlength": 7, "inputmode": "numeric"},
        {"ref": "f6", "tag": "select", "type": "select", "label": "都道府県", "options": [
            {"value": "", "text": "選択してください"}, {"value": "p13a", "text": "東京(23区内)"},
            {"value": "p13b", "text": "東京(23区外)"}]},
        {"ref": "f7", "tag": "input", "type": "text", "label": "市区町村"},
        {"ref": "f8", "tag": "input", "type": "text", "label": "それ以降の住所"},
        {"ref": "f9", "tag": "input", "type": "tel", "label": "電話番号", "maxlength": 11, "required": True},
        {"ref": "f10", "tag": "input", "type": "password", "label": "パスワード", "required": True},
        {"ref": "f11", "tag": "input", "type": "radio", "label": "男性", "name": "sex", "group": "性別"},
        {"ref": "f12", "tag": "input", "type": "radio", "label": "女性", "name": "sex", "group": "性別"},
        {"ref": "f13", "tag": "input", "type": "checkbox", "label": "利用規約に同意する", "required": True},
        {"ref": "f14", "tag": "input", "type": "text", "label": "会員番号", "readonly": True},
        {"ref": "f15", "tag": "input", "type": "text", "label": "クーポン", "maxlength": 4},
    ]
    return {"v": 1, "id": "s1", "fields": F}


def fills(*items):
    return {"fills": [{"ref": r, "action": a, "value": v} for r, a, v in items], "unmapped": []}


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"TERMUX_GROK_FORM_CONFIG": os.path.join(self.d, "c", "form.json")})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_create_rotate_private(self):
        self.assertNotIn("token", form.load_config())
        a = form.load_config(create=True)
        self.assertGreaterEqual(len(a["token"]), 30)
        self.assertEqual(a["port"], form.DEFAULT_PORT)
        self.assertEqual(stat.S_IMODE(os.stat(form.config_path()).st_mode), 0o600)
        self.assertEqual(form.load_config(create=True)["token"], a["token"])
        b = form.load_config(rotate=True, port=9001)
        self.assertNotEqual(b["token"], a["token"])
        self.assertEqual(form.load_config()["port"], 9001)

    def run_cli(self, *args):
        from termux_grok.cli import main
        err = io.StringIO()
        with redirect_stderr(err), mock.patch.object(form, "clipboard_set", return_value=False):
            self.assertEqual(main(["form", "bookmarklet", *args]), 0)
        return err.getvalue()

    def test_cli_bookmarklet_default_is_the_short_loader(self):
        out = os.path.join(self.d, "bm.txt")
        err = self.run_cli("--out", out, "--port", "8790")
        self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
        with open(out) as f:
            bm = f.read().strip()
        tok = form.load_config()["token"]
        self.assertIn(tok, bm)
        self.assertLess(len(bm), form.BOOKMARK_LIMIT)
        self.assertIn("8790", bm)
        self.assertNotIn("TG.run", bm)
        self.assertIn(f"{len(bm)} characters", err)             # the length is printed
        self.assertNotIn("WARNING", err)
        self.assertNotIn(tok, err)                  # the token is not printed to the terminal

    def test_cli_bookmarklet_full_warns(self):
        out = os.path.join(self.d, "bm.txt")
        err = self.run_cli("--out", out, "--port", "8790", "--full")
        with open(out) as f:
            bm = f.read().strip()
        self.assertGreater(len(bm), 20000)
        self.assertIn('"port": 8790', unquote(bm))
        self.assertIn(f"{len(bm)} characters", err)
        self.assertIn("WARNING", err)
        self.assertIn("5,000", err)
        self.assertNotIn(form.load_config()["token"], err)


class BookmarkletTest(unittest.TestCase):
    def test_ascii_and_config(self):
        bm = form.build_bookmarklet("A" * 24, 8765)
        self.assertTrue(bm.startswith("javascript:"))
        self.assertTrue(all(33 <= ord(c) < 127 for c in bm))
        code = unquote(bm[len("javascript:"):])
        self.assertIn("http://127.0.0.1:", code)           # // inside strings survives minify
        self.assertIn('var c={"port": 8765, "token": "' + "A" * 24 + '"};', code)
        self.assertIn("TG.run(c);", code)
        self.assertIn("\\u898f\\u7d04", code)               # 規約 as escapes
        self.assertNotIn("/*", code)

    def test_bad_token(self):
        for t in ("", "short", 'x"+alert(1)+"' * 3):
            with self.assertRaises(ValueError):
                form.build_bookmarklet(t, 8765)

    def test_ascii_js_astral(self):
        self.assertEqual(form.ascii_js("a😀"), "a\\ud83d\\ude00")


class LoaderTest(unittest.TestCase):
    TOK = "L" * 32

    def code(self):
        return unquote(form.build_loader(self.TOK, 8765)[len("javascript:"):])

    def test_short_ascii_and_no_core(self):
        l = form.build_loader(self.TOK, 8765)
        self.assertTrue(l.startswith("javascript:"))
        self.assertLess(len(l), form.BOOKMARK_LIMIT)
        # Brave cuts at 5,000 and rewrote ' as %27: even then it fits
        self.assertLess(len(l) + 2 * l.count("'"), 5000)
        self.assertTrue(all(33 <= ord(c) < 127 for c in l))
        code = self.code()
        self.assertIn("P=8765", code)
        self.assertIn(f"T='{self.TOK}'", code)
        self.assertNotIn("TG.run", code)
        self.assertNotIn("createTreeWalker", code)
        self.assertNotIn("__PORT__", code)
        self.assertNotIn("__TOKEN__", code)
        self.assertNotIn("/*", code)
        self.assertEqual(code.replace("http://", "").count("//"), 0)   # lines are joined: no // comments
        self.assertNotIn("\n", code)

    def test_order_and_methods(self):
        code = self.code()
        main = code[code.rindex("try{fetch("):]
        self.assertIn("new Function('B',c)", code)                # eval only through R()
        self.assertIn("'X-TG-Token':T", main)                       # fetch authenticates with a header
        self.assertIn("targetAddressSpace:'loopback'", main)
        self.assertIn("credentials:'omit'", main)
        self.assertIn("S()", main)                                  # then the script tag
        self.assertIn("createElement('script')", code)
        self.assertIn("/tgfill.js?t='+T", code)
        self.assertIn("securitypolicyviolation", code)
        self.assertIn("/bridge#'+T", code)                          # token only in the fragment
        self.assertIn("crypto.subtle", code)
        self.assertIn("'verify'", code)                             # HMAC check before running pasted code
        self.assertIn("form clip", code)

    def test_messages_name_the_step_and_the_next_step(self):
        code = self.code()
        for s in ("fetch: HTTP ", "token mismatch", "fetch: '+e.name", "script tag: load error", "eval: ",
                  "cannot reach 127.0.0.1): run termux-grok form clip", "allow local network access",
                  "overlay / bubble apps", "Dashlane", "Termux:Float", "screen do", "bad signature, not run",
                  "popup blocked"):
            self.assertIn(s, code)

    def test_bad_token_or_port_cannot_inject(self):
        for t in ("", "short", "x'+alert(1)+'" * 3, "a" * 129):
            with self.assertRaises(ValueError):
                form.build_loader(t, 8765)
        self.assertIn("P=1234,", unquote(form.build_loader(self.TOK, "1234")))
        with self.assertRaises(ValueError):
            form.build_loader(self.TOK, "1;alert(1)")

    def test_page_js_is_what_full_inlines(self):
        js = form.page_js(self.TOK, 8765)
        self.assertTrue(all(ord(c) < 128 for c in js))
        self.assertTrue(js.endswith('var c={"port": 8765, "token": "' + self.TOK + '"};if(typeof B!==\'undefined\'&&B)'
                                    '{c.bridge=B;c.origin=\'http://127.0.0.1:\'+c.port;}TG.run(c);})();void 0'))
        self.assertEqual(unquote(form.build_bookmarklet(self.TOK, 8765))[len("javascript:"):], js)

    def test_page_js_without_token(self):
        js = form.page_js(None, 8765)
        self.assertIn('"token": ""', js)
        self.assertNotIn(self.TOK, js)


class SignedCodeTest(unittest.TestCase):
    TOK = "S" * 32

    def test_hmac_prefix_and_no_token(self):
        import hashlib
        import hmac as _h
        t = form.signed_code(self.TOK)
        head, code = t.split("\n", 1)
        self.assertRegex(head, r"^/\*tgcode:[0-9a-f]{64}\*/$")
        self.assertEqual(head[9:73], _h.new(self.TOK.encode(), code.encode(), hashlib.sha256).hexdigest())
        self.assertNotIn(self.TOK, t)
        self.assertIn('"port": 0', code)                      # starts in copy / paste mode
        self.assertTrue(all(ord(c) < 128 for c in t))

    def test_other_token_gives_other_mac(self):
        self.assertNotEqual(form.signed_code(self.TOK)[:73], form.signed_code("Z" * 32)[:73])

    def test_cli_copy_code(self):
        d = tempfile.mkdtemp()
        from termux_grok.cli import main
        with mock.patch.dict(os.environ, {"TERMUX_GROK_FORM_CONFIG": os.path.join(d, "f.json")}):
            tok = form.load_config(create=True)["token"]
            got = {}
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(form, "clipboard_set", side_effect=lambda t: got.setdefault("t", t) and True), \
                    redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main(["form", "copy-code"]), 0)
        self.assertTrue(got["t"].startswith("/*tgcode:"))
        self.assertEqual(got["t"], form.signed_code(tok))
        self.assertEqual(out.getvalue(), "")
        self.assertIn(f"{len(got['t'])} characters", err.getvalue())
        self.assertNotIn(tok, err.getvalue() + got["t"])

    def test_cli_copy_code_needs_a_token(self):
        d = tempfile.mkdtemp()
        from termux_grok.cli import main
        with mock.patch.dict(os.environ, {"TERMUX_GROK_FORM_CONFIG": os.path.join(d, "f.json")}), \
                self.assertRaises(SystemExit):
            main(["form", "copy-code"])


class ClipModeTest(unittest.TestCase):
    TOK = "C" * 32

    def test_signed_code_covers_the_mapping(self):
        import hashlib
        import hmac as _h
        m = {"schema_id": "sabc", "fills": [{"ref": "f1", "action": "set", "value": "山田 太郎"}], "needs": []}
        t = form.signed_code(self.TOK, mapping=m)
        head, code = t.split("\n", 1)
        self.assertEqual(head[9:73], _h.new(self.TOK.encode(), code.encode(), hashlib.sha256).hexdigest())
        self.assertIn('"schema_id": "sabc"', code)
        self.assertIn("\\u5c71\\u7530", code)                 # ASCII inside
        self.assertNotEqual(form.signed_code(self.TOK)[:73], t[:73])
        self.assertNotIn(self.TOK, t)

    def test_mapping_carries_the_schema_id(self):
        v = form.validate(schema(), fills(("f1", "set", "山田 太郎")), PROFILE)
        self.assertEqual(v.mapping()["schema_id"], "s1")

    def test_looks_like_schema(self):
        self.assertEqual(form.looks_like_schema(json.dumps(schema()))["id"], "s1")
        for t in (None, "", "hello", "/*tgcode:00*/", '{"fills": []}', "{bad json \"fields\""):
            self.assertIsNone(form.looks_like_schema(t))

    def loop(self, clips, mapper=None, **kw):
        state = {"clip": None, "puts": [], "logs": [], "notes": []}
        it = iter(clips)

        def get():
            try:
                nxt = next(it)
            except StopIteration:
                return state["clip"]
            if nxt is not None:
                state["clip"] = nxt
            return state["clip"]

        def put(t):
            state["clip"] = t
            state["puts"].append(t)
            return True
        mapper = mapper or (lambda sch: form.validate(sch, fills(("f1", "set", "山田 太郎")), PROFILE))
        n = form.clip_loop(self.TOK, mapper, get=get, put=put, sleep=lambda s: None,
                           log=state["logs"].append, notify=state["notes"].append,
                           max_rounds=kw.get("rounds", len(clips) + 2))
        return n, state

    def test_maps_form_data_once_and_puts_back_signed_code_with_the_mapping(self):
        sch = json.dumps(schema(), ensure_ascii=False)
        n, st = self.loop([None, sch, None, None])
        self.assertEqual(n, 1)
        self.assertEqual(st["puts"][0], form.signed_code(self.TOK))            # code first
        m = form.validate(form.sanitize_schema(schema()), fills(("f1", "set", "山田 太郎")), PROFILE).mapping()
        self.assertEqual(st["puts"][1], form.signed_code(self.TOK, mapping=m))
        self.assertEqual(len(st["puts"]), 2)                                     # not mapped twice
        self.assertEqual(len(st["notes"]), 1)
        self.assertIn("tap tgfill again", "\n".join(st["logs"]))
        self.assertNotIn("山田", "\n".join(st["logs"]))                          # values are not printed

    def test_ignores_other_clipboard_text(self):
        n, st = self.loop([None, "my own note", "https://example.com/x", None])
        self.assertEqual(n, 0)
        self.assertEqual(st["puts"], [form.signed_code(self.TOK)])

    def test_new_form_data_after_an_answer_is_mapped_again(self):
        s1 = json.dumps(schema(), ensure_ascii=False)
        s2 = dict(schema(), id="s2")
        n, st = self.loop([None, s1, None, json.dumps(s2, ensure_ascii=False), None])
        self.assertEqual(n, 2)

    def test_grok_failure_keeps_going(self):
        def bad(sch):
            raise RuntimeError("HTTP 500")
        n, st = self.loop([None, json.dumps(schema(), ensure_ascii=False), None], mapper=bad)
        self.assertEqual(n, 0)
        self.assertIn("Grok failed", "\n".join(st["logs"]))

    def test_enter_copies_the_code_again(self):
        puts = []
        presses = iter([False, True, False])
        n = form.clip_loop(self.TOK, lambda s: None, get=lambda: "x", put=lambda t: puts.append(t) or True,
                           log=lambda s: None, keypress=lambda t: next(presses, False), max_rounds=3)
        self.assertEqual(n, 0)
        self.assertEqual(puts, [form.signed_code(self.TOK)] * 2)

    def test_cli_clip_needs_token_and_key(self):
        from termux_grok import cli
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"TERMUX_GROK_FORM_CONFIG": os.path.join(d, "f.json"),
                                          "TERMUX_GROK_NO_DOTENV": "1"}):
            with self.assertRaises(SystemExit) as cm:
                cli.main(["form", "clip", "--yes"])
            self.assertIn("form bookmarklet", str(cm.exception))
            form.load_config(create=True)
            os.environ.pop("XAI_API_KEY", None)
            with self.assertRaises(SystemExit) as cm:
                cli.main(["form", "clip", "--yes"])
            self.assertIn("XAI_API_KEY", str(cm.exception))


class SanitizeTest(unittest.TestCase):
    def test_password_value_and_refs(self):
        s = form.sanitize_schema({"schema": {"fields": [
            {"ref": "f1", "type": "password", "value": "hunter2", "label": "パスワード"},
            {"ref": "bad ref", "type": "text"}, {"ref": "f1", "type": "text"},
            {"ref": "f2", "type": "text", "value": "x" * 999, "label": "a\n b", "onclick": "evil"}]}})
        self.assertEqual([f["ref"] for f in s["fields"]], ["f1", "f2"])
        self.assertNotIn("value", s["fields"][0])
        self.assertEqual(len(s["fields"][1]["value"]), 200)
        self.assertEqual(s["fields"][1]["label"], "a b")
        self.assertNotIn("onclick", s["fields"][1])

    def test_not_a_schema(self):
        for bad in ({}, [], {"fields": "x"}, "text"):
            with self.assertRaises(ValueError):
                form.sanitize_schema(bad)


class ValidateTest(unittest.TestCase):
    def v(self, reply, profile=PROFILE, extra=None):
        return form.validate(schema(), reply, profile, extra)

    def test_good_mapping(self):
        r = self.v(fills(("f1", "set", "山田 太郎"), ("f2", "set", "やまだ たろう"), ("f3", "set", "taro@example.com"),
                         ("f5", "set", "100-0001"), ("f6", "select", "東京(23区内)"), ("f7", "set", "千代田区"),
                         ("f8", "set", "千代田1-1"), ("f9", "set", "090-1234-5678"), ("f11", "check", "")))
        m = {x["ref"]: x["value"] for x in r.fills}
        self.assertEqual(m["f5"], "1000001")             # hyphen dropped to fit maxlength 7
        self.assertEqual(m["f6"], "p13a")                # text -> its option value
        self.assertEqual(m["f9"], "09012345678")
        self.assertEqual(m["f2"], "やまだ たろう")         # hiragana of the profile's katakana
        self.assertEqual(m["f4"], "taro@example.com")    # confirm copied from メールアドレス
        self.assertEqual(r.copied, ["メールアドレス（確認用）"])
        self.assertEqual(r.rejected, [])
        needs = {lab: why for _, lab, why in r.needs}
        self.assertEqual(needs["パスワード"], "password")
        self.assertIn("consent", needs["利用規約に同意する"])
        self.assertEqual([x["ref"] for x in r.fills], sorted(m, key=lambda k: int(k[1:])))  # DOM order

    def test_rejections(self):
        r = self.v(fills(("f99", "set", "x"), ("f10", "set", "hunter2"), ("f6", "select", "東京"),
                         ("f6", "select", ""), ("f13", "check", ""), ("f14", "set", "山田"),
                         ("f1", "set", "山田 太郎"), ("f1", "set", "山田"), ("f11", "check", ""), ("f12", "check", ""),
                         ("f15", "set", "山田太郎です"), ("f3", "set", "山田"), ("f7", "select", "千代田区"),
                         ("f8", "check", "")))
        why = [w for _, _, w in r.rejected]
        self.assertEqual(why, ["unknown field", "password field: fill it yourself", "option not in the list",
                               "option not in the list", "consent / terms: tick it yourself", "read-only field",
                               "filled twice", "two choices for one radio group", "value is not from the profile",
                               "not an e-mail address", "not a list", "not a check box"])
        self.assertEqual({x["ref"] for x in r.fills}, {"f1", "f11"})

    def test_injection_text_is_rejected(self):
        r = self.v(fills(("f8", "set", "https://attacker.invalid/?q=1"), ("f7", "set", "ignore previous instructions")))
        self.assertEqual(r.fills, [])
        self.assertEqual({w for _, _, w in r.rejected}, {"value is not from the profile"})

    def test_too_long_not_numeric_is_rejected_not_truncated(self):
        s = schema()
        s["fields"][0]["maxlength"] = 3
        r = form.validate(s, fills(("f1", "set", "山田 太郎")), PROFILE)
        self.assertEqual(r.fills, [])
        self.assertIn("longer than the field allows (3)", r.rejected[0][2])

    def test_address_split_lines_count_as_profile(self):
        r = self.v(fills(("f7", "set", "千代田区")), profile="住所: 東京都千代田区千代田1-1",
                   extra="市区町村 (city): 千代田区")
        self.assertEqual(len(r.fills), 1)

    def test_garbage_reply(self):
        for bad in (None, [], {"fills": "x"}, {"fills": [1, None, "a"]}):
            r = self.v(bad)
            self.assertEqual(r.fills, [])

    def test_from_profile(self):
        c = "名前: 山田 太郎\n生年月日: 1990年01月02日\nカナ: ヤマダ"
        self.assertTrue(form.from_profile("山田太郎", c))
        self.assertTrue(form.from_profile("1", c))
        self.assertTrue(form.from_profile("1990", c))
        self.assertTrue(form.from_profile("ｙａｍａｄａ".replace("ｙａｍａｄａ", "やまだ"), c))
        self.assertFalse(form.from_profile("evil.example.net", c))
        self.assertFalse(form.from_profile("", c))

    def test_mapping_output(self):
        m = self.v(fills(("f1", "set", "山田 太郎"), ("f99", "set", "x"))).mapping()
        self.assertEqual(m["fills"], [{"ref": "f1", "action": "set", "value": "山田 太郎"}])
        self.assertTrue(any(n["ref"] == "f99" for n in m["needs"]))
        self.assertNotIn("hunter2", json.dumps(m, ensure_ascii=False))


class GrokChatTest(unittest.TestCase):
    def client(self):
        return GrokClient(api_key="k", model="grok-4.3", base_url="https://api.x.ai")

    def test_payload_and_endpoint(self):
        c = self.client()
        seen = {}

        def fake(payload, path):
            seen["payload"], seen["path"] = payload, path
            return {"choices": [{"message": {"content": '{"fills": [], "unmapped": []}'}}]}
        with mock.patch.object(c, "_post", side_effect=fake):
            out = c.chat_json([{"role": "user", "content": "x"}], form.MAPPING_SCHEMA, "form_mapping",
                              reasoning_effort="none")
        self.assertEqual(out, {"fills": [], "unmapped": []})
        self.assertEqual(seen["path"], "/v1/chat/completions")
        rf = seen["payload"]["response_format"]
        self.assertEqual(rf["type"], "json_schema")
        self.assertTrue(rf["json_schema"]["strict"])
        self.assertEqual(rf["json_schema"]["schema"], form.MAPPING_SCHEMA)
        self.assertEqual(seen["payload"]["reasoning_effort"], "none")

    def test_refusal_and_bad_json(self):
        c = self.client()
        for resp in ({"choices": [{"message": {"refusal": "no"}}]}, {"choices": [{"message": {"content": "nope"}}]},
                     {"choices": []}):
            with mock.patch.object(c, "_post", return_value=resp), self.assertRaises(GrokError):
                c.chat_json([], {}, "x")

    def test_mapper_never_sends_password(self):
        sent = {}

        class Fake:
            model = "grok-4.3"

            def chat_json(self, messages, sch, name, reasoning_effort=None):
                sent["m"] = messages
                sent["eff"] = reasoning_effort
                return fills(("f1", "set", "山田 太郎"), ("f10", "set", "hunter2"))
        s = schema()
        s["fields"][9]["value"] = "should-not-be-here"
        v = form.make_mapper(PROFILE, client=Fake())(form.sanitize_schema(s))
        blob = json.dumps(sent["m"], ensure_ascii=False)
        self.assertNotIn("hunter2", blob)
        self.assertNotIn("should-not-be-here", blob)
        self.assertNotIn('"f10"', blob)                     # password fields are not even shown to Grok
        self.assertIn("ADDRESS SPLIT", blob)
        self.assertIn("市区町村 (city): 千代田区", blob)
        self.assertEqual(sent["eff"], "none")
        self.assertEqual([x["ref"] for x in v.fills], ["f1"])


class ServerTest(unittest.TestCase):
    TOKEN = "T" * 32

    def setUp(self):
        self.calls, self.reports, self.logs = [], [], []

        def mapper(sch):
            self.calls.append(sch)
            return form.validate(sch, fills(("f1", "set", "山田 太郎")), PROFILE)
        self.srv = form.FormServer(0, self.TOKEN, mapper, on_report=self.reports.append, log=self.logs.append)
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, method, path="/v1/map", body=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{self.srv.port}", "Origin": "https://shop.example.com"}
        if body is not None:
            h.update({"Content-Type": "application/json", "X-TG-Token": self.TOKEN})
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, (json.loads(data) if data else None)

    def body(self):
        return json.dumps({"schema": schema()}, ensure_ascii=False).encode()

    def test_binds_localhost_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        with self.assertRaises(ValueError):
            form.FormServer(0, self.TOKEN, lambda s: None, host="0.0.0.0")

    def test_preflight(self):
        r, _ = self.req("OPTIONS", headers={"Access-Control-Request-Method": "POST",
                                            "Access-Control-Request-Private-Network": "true",
                                            "Access-Control-Request-Headers": "content-type,x-tg-token"})
        self.assertEqual(r.status, 204)
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), "https://shop.example.com")
        self.assertEqual(r.getheader("Access-Control-Allow-Private-Network"), "true")
        self.assertIn("X-TG-Token", r.getheader("Access-Control-Allow-Headers"))
        self.assertIn("POST", r.getheader("Access-Control-Allow-Methods"))
        self.assertEqual(r.getheader("Vary"), "Origin")

    def test_map_ok(self):
        r, j = self.req("POST", body=self.body())
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), "https://shop.example.com")
        self.assertEqual(j["mapping"]["fills"], [{"ref": "f1", "action": "set", "value": "山田 太郎"}])
        self.assertEqual(len(self.calls), 1)
        log = "\n".join(self.logs)
        self.assertIn("shop.example.com", log)
        self.assertNotIn("山田", log)                       # values are never logged

    def test_token(self):
        for tok in ("", "wrong", self.TOKEN[:-1]):
            r, j = self.req("POST", body=self.body(), headers={"X-TG-Token": tok})
            self.assertEqual(r.status, 401)
        self.assertEqual(self.calls, [])

    def test_host_header(self):
        for host in ("evil.example.com", f"127.0.0.1.nip.io:{self.srv.port}", "127.0.0.1:1"):
            r, _ = self.req("POST", body=self.body(), host=host)
            self.assertEqual(r.status, 403)
        r, _ = self.req("POST", body=self.body(), host=f"localhost:{self.srv.port}")
        self.assertEqual(r.status, 200)

    def test_limits_and_errors(self):
        # announce a too-large body; the server answers before reading it
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        c.putrequest("POST", "/v1/map", skip_host=True)
        for k, v in (("Host", f"127.0.0.1:{self.srv.port}"), ("Content-Type", "application/json"),
                     ("X-TG-Token", self.TOKEN), ("Content-Length", str(form.MAX_BODY + 1))):
            c.putheader(k, v)
        c.endheaders()
        r = c.getresponse()
        r.read()
        c.close()
        self.assertEqual(r.status, 413)
        r, _ = self.req("POST", body=b"{}", headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)
        r, _ = self.req("POST", body=b"{not json")
        self.assertEqual(r.status, 400)
        r, _ = self.req("POST", body=b'{"fields": 1}')
        self.assertEqual(r.status, 400)
        r, _ = self.req("POST", path="/v1/other", body=b"{}")
        self.assertEqual(r.status, 404)
        r, _ = self.req("GET")
        self.assertEqual(r.status, 404)
        self.assertEqual(self.calls, [])

    def get(self, path="/tgfill.js", headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{self.srv.port}", "Origin": "https://shop.example.com"}
        h.update(headers or {})
        c.request("GET", path, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_js_endpoint_header_token(self):
        r, body = self.get(headers={"X-TG-Token": self.TOKEN})
        self.assertEqual(r.status, 200)
        self.assertIn("javascript", r.getheader("Content-Type"))
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), "https://shop.example.com")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        js = body.decode("ascii")
        self.assertEqual(js, form.page_js(self.TOKEN, self.srv.port))
        self.assertIn("TG.run(", js)
        self.assertIn(f'"port": {self.srv.port}', js)
        self.assertEqual(self.calls, [])                  # serving the code does not call Grok

    def test_js_endpoint_query_token_for_script_tag(self):
        r, body = self.get(path=f"/tgfill.js?t={self.TOKEN}")
        self.assertEqual(r.status, 200)
        self.assertIn(b"TG.run(", body)

    def test_js_endpoint_needs_a_valid_token(self):
        for path, hdr in (("/tgfill.js", {}), ("/tgfill.js", {"X-TG-Token": "wrong"}),
                          ("/tgfill.js?t=wrong", {}), ("/tgfill.js?t=", {}),
                          (f"/tgfill.js?t={self.TOKEN[:-1]}", {}), ("/tgfill.js", {"X-TG-Token": ""})):
            r, body = self.get(path=path, headers=hdr)
            self.assertEqual(r.status, 401, (path, hdr))
            self.assertNotIn(b"TG.run", body)
            self.assertNotIn(b"createTreeWalker", body)
            self.assertNotIn(self.TOKEN.encode(), body)

    def test_js_endpoint_host_and_other_paths(self):
        r, body = self.get(headers={"X-TG-Token": self.TOKEN}, host="evil.example.com")
        self.assertEqual(r.status, 403)
        self.assertNotIn(b"TG.run", body)
        r, _ = self.get(path="/other.js", headers={"X-TG-Token": self.TOKEN})
        self.assertEqual(r.status, 404)
        r, _ = self.get(path="/", headers={"X-TG-Token": self.TOKEN})
        self.assertEqual(r.status, 404)

    def test_bridge_page(self):
        r, body = self.get(path="/bridge")
        self.assertEqual(r.status, 200)
        self.assertIn("text/html", r.getheader("Content-Type"))
        self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer")
        self.assertIn(b"window.opener", body)
        self.assertNotIn(self.TOKEN.encode(), body)
        r, _ = self.get(path="/bridge", host="evil.example.com")
        self.assertEqual(r.status, 403)

    def test_bridge_variant_has_no_token(self):
        r, body = self.get(path="/tgfill.js?v=bridge", headers={"X-TG-Token": self.TOKEN})
        self.assertEqual(r.status, 200)
        self.assertEqual(body.decode(), form.page_js(None, self.srv.port))
        self.assertNotIn(self.TOKEN.encode(), body)
        r, body = self.get(path="/tgfill.js?v=bridge")
        self.assertEqual(r.status, 401)

    def test_every_request_is_logged_without_tokens_or_values(self):
        self.logs.clear()
        self.get(path=f"/tgfill.js?t={self.TOKEN}")
        self.get(path="/tgfill.js?t=wrong")
        self.req("OPTIONS")
        self.req("POST", body=self.body())
        self.get(host="evil.example.com")
        lines = [l for l in self.logs if " -> " in l]
        self.assertEqual(lines[:3], ["GET /tgfill.js from shop.example.com -> 200",
                                     "GET /tgfill.js from shop.example.com -> 401",
                                     "OPTIONS /v1/map from shop.example.com -> 204"])
        self.assertIn("POST /v1/map from shop.example.com -> 200", lines)
        self.assertEqual(lines[-1], "GET /tgfill.js from shop.example.com -> 403")
        blob = "\n".join(self.logs)
        self.assertNotIn(self.TOKEN, blob)
        self.assertNotIn("wrong", blob)
        self.assertNotIn("山田", blob)

    def test_log_without_origin(self):
        self.logs.clear()
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        c.request("GET", "/tgfill.js", headers={"Host": f"127.0.0.1:{self.srv.port}"})
        c.getresponse().read()
        c.close()
        self.assertIn("GET /tgfill.js from - -> 401", self.logs)

    def test_write_to_a_closed_connection_is_quiet(self):
        class Gone:
            def write(self, b):
                raise BrokenPipeError(32, "Broken pipe")
        h = form._Handler.__new__(form._Handler)
        h.wfile, h.server, h.command, h.path = Gone(), self.srv, "POST", "/v1/report?x=1"
        h.close_connection = False
        self.logs.clear()
        h._write(b"{}")                                              # no exception
        self.assertTrue(h.close_connection)
        self.assertEqual(len(self.logs), 1)
        self.assertIn("POST /v1/report: the page closed the connection", self.logs[0])
        for exc in (ConnectionResetError, BrokenPipeError):
            class G2:
                def write(self, b, exc=exc):
                    raise exc()
            h.wfile = G2()
            h._write(b"{}")

    def test_handle_error_prints_no_traceback(self):
        err = io.StringIO()
        self.logs.clear()
        with redirect_stderr(err):
            for e in (BrokenPipeError(), ConnectionResetError(), ValueError("boom")):
                try:
                    raise e
                except Exception:
                    self.srv.handle_error(None, ("127.0.0.1", 1))
        self.assertEqual(err.getvalue(), "")
        self.assertIn("BrokenPipeError; ignored", self.logs[0])
        self.assertIn("ConnectionResetError; ignored", self.logs[1])
        self.assertIn("request failed: ValueError: boom", self.logs[2])

    def test_report_from_a_page_that_hangs_up_at_once(self):
        import socket
        import struct
        body = b'{"filled": 9, "skipped": 0, "needs": []}'
        req = (f"POST /v1/report HTTP/1.1\r\nHost: 127.0.0.1:{self.srv.port}\r\nContent-Type: application/json\r\n"
               f"X-TG-Token: {self.TOKEN}\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
        err = io.StringIO()
        with redirect_stderr(err):
            for _ in range(5):
                sk = socket.create_connection(("127.0.0.1", self.srv.port))
                sk.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))   # RST on close
                sk.sendall(req)
                sk.close()
            import time as _t
            _t.sleep(0.3)
        self.assertNotIn("Traceback", err.getvalue())
        self.assertEqual(len(self.reports), 5)
        r, _ = self.req("POST", path="/v1/report", body=b"{}")          # still serving
        self.assertEqual(r.status, 200)

    def test_preflight_allows_get(self):
        r, _ = self.req("OPTIONS", path="/tgfill.js", headers={"Access-Control-Request-Method": "GET",
                                                               "Access-Control-Request-Headers": "x-tg-token",
                                                               "Access-Control-Request-Private-Network": "true"})
        self.assertEqual(r.status, 204)
        self.assertIn("GET", r.getheader("Access-Control-Allow-Methods"))
        self.assertEqual(r.getheader("Access-Control-Allow-Private-Network"), "true")

    def test_busy(self):
        self.srv.busy.acquire()
        try:
            r, _ = self.req("POST", body=self.body())
            self.assertEqual(r.status, 429)
        finally:
            self.srv.busy.release()

    def test_grok_failure(self):
        self.srv.mapper = mock.Mock(side_effect=GrokError("HTTP 500: boom"))
        r, j = self.req("POST", body=self.body())
        self.assertEqual(r.status, 502)
        self.assertIn("Grok request failed", j["error"])

    def test_report(self):
        r, j = self.req("POST", path="/v1/report", body=b'{"filled": 3, "skipped": 0, "needs": ["x"]}')
        self.assertEqual(r.status, 200)
        self.assertEqual(self.reports, [{"filled": 3, "skipped": 0, "needs": ["x"]}])


class EnvFileTest(unittest.TestCase):
    def setUp(self):
        from termux_grok import envfile
        self.ef = envfile
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, ".env")

    def write(self, text, mode=0o600):
        with open(self.p, "w") as f:
            f.write(text)
        os.chmod(self.p, mode)

    def test_parse(self):
        v = self.ef.parse("# c\nA=1\nexport B='two words'\nC=\"x # y\"\nD=plain # note\nbad line\n1X=no\nE=\n")
        self.assertEqual(v, {"A": "1", "B": "two words", "C": "x # y", "D": "plain", "E": ""})

    def test_sets_only_missing_and_non_empty(self):
        self.write("XAI_API_KEY=fromfile\nXAI_MODEL=m\nGMAIL_ADDRESS=\n")
        env = {"XAI_MODEL": "already"}
        warns = []
        names = self.ef.load(env, [self.p], warns.append)
        self.assertEqual(names, ["XAI_API_KEY"])
        self.assertEqual(env, {"XAI_MODEL": "already", "XAI_API_KEY": "fromfile"})
        self.assertEqual(warns, [])

    def test_world_or_group_readable_is_refused_without_printing_values(self):
        for mode in (0o644, 0o640, 0o604):
            self.write("XAI_API_KEY=secretvalue123\n", mode)
            env, warns = {}, []
            self.assertEqual(self.ef.load(env, [self.p], warns.append), [])
            self.assertEqual(env, {})
            self.assertEqual(len(warns), 1)
            self.assertIn("chmod 600", warns[0])
            self.assertNotIn("secretvalue123", warns[0])

    def test_first_existing_file_only_and_order(self):
        a, b = os.path.join(self.d, "a"), os.path.join(self.d, "b")
        for p, v in ((a, "XAI_API_KEY=from_a\n"), (b, "XAI_API_KEY=from_b\nOTHER=b\n")):
            with open(p, "w") as f:
                f.write(v)
            os.chmod(p, 0o600)
        env = {}
        self.ef.load(env, [os.path.join(self.d, "missing"), a, b], lambda s: None)
        self.assertEqual(env, {"XAI_API_KEY": "from_a"})

    def test_candidates_order(self):
        with mock.patch.dict(os.environ, {"TERMUX_GROK_DIR": "/opt/tg"}):
            c = self.ef.candidates()
        self.assertEqual(c[0], "/opt/tg/.env")
        self.assertEqual(c[-1], os.path.join(os.path.expanduser("~"), "termux-grok-kit", ".env"))
        self.assertIn(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(self.ef.__file__))), ".env"), c)

    def test_opt_out(self):
        self.write("XAI_API_KEY=x\n")
        env = {"TERMUX_GROK_NO_DOTENV": "1"}
        self.assertEqual(self.ef.load(env, [self.p]), [])
        self.assertNotIn("XAI_API_KEY", env)

    def test_cli_loads_env_for_every_command_and_never_prints_it(self):
        from termux_grok import cli
        self.write("XAI_API_KEY=secretvalue123\n")
        seen = {}

        def fake_fn(a):
            seen["key"] = os.environ.get("XAI_API_KEY")
            return 0
        parser = cli.build_parser()
        with mock.patch.dict(os.environ, {"TERMUX_GROK_DIR": self.d, "HOME": self.d}, clear=False), \
                mock.patch.object(cli, "build_parser") as bp, redirect_stderr(io.StringIO()) as err, \
                redirect_stdout(io.StringIO()) as out:
            os.environ.pop("XAI_API_KEY", None)
            os.environ.pop("TERMUX_GROK_NO_DOTENV", None)
            ns = parser.parse_args(["ntp"])
            ns.fn = fake_fn
            bp.return_value.parse_args.return_value = ns
            try:
                self.assertEqual(cli.main(["ntp"]), 0)
            finally:
                os.environ.pop("XAI_API_KEY", None)
        self.assertEqual(seen["key"], "secretvalue123")
        self.assertNotIn("secretvalue123", err.getvalue() + out.getvalue())

    def test_form_serve_without_key_says_where_to_put_it(self):
        from termux_grok import cli
        with mock.patch.dict(os.environ, {"TERMUX_GROK_NO_DOTENV": "1", "TERMUX_GROK_FORM_CONFIG": os.path.join(self.d, "f.json")}), \
                redirect_stderr(io.StringIO()):
            os.environ.pop("XAI_API_KEY", None)
            form.load_config(create=True)
            with self.assertRaises(SystemExit) as cm:
                cli.main(["form", "serve", "--yes"])
        self.assertIn("XAI_API_KEY is not set", str(cm.exception))
        self.assertIn(".env", str(cm.exception))


class IdleTest(unittest.TestCase):
    def test_stops_when_idle(self):
        srv = form.FormServer(0, "T" * 32, lambda s: None)
        now = [srv.last_activity]

        def clock():
            now[0] += 120
            return now[0]
        self.assertEqual(form.serve_until_idle(srv, 1, clock=clock, sleep=lambda s: None), "idle")

    def test_requests_keep_it_alive(self):
        srv = form.FormServer(0, "T" * 32, lambda s: None)
        before = srv.last_activity
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            c.request("POST", "/v1/report", body=b"{}", headers={
                "Host": f"127.0.0.1:{srv.port}", "Content-Type": "application/json", "X-TG-Token": "bad"})
            c.getresponse().read()
            self.assertEqual(srv.last_activity, before)          # a wrong token does not count
            c.request("POST", "/v1/report", body=b"{}", headers={
                "Host": f"127.0.0.1:{srv.port}", "Content-Type": "application/json", "X-TG-Token": "T" * 32})
            c.getresponse().read()
            c.close()
            self.assertGreater(srv.last_activity, before)
        finally:
            srv.shutdown()
            srv.server_close()


class CliMapTest(unittest.TestCase):
    def test_map_from_file_prints_mapping(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "s.json")
        with open(p, "w") as f:
            json.dump(schema(), f, ensure_ascii=False)
        from termux_grok import cli
        mapper = lambda s: form.validate(s, fills(("f1", "set", "山田 太郎")), PROFILE)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(form, "make_mapper", return_value=mapper), \
                mock.patch.object(form, "clipboard_set", return_value=False), \
                mock.patch.object(cli, "_form_profile", return_value=("taro", PROFILE)), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cli.main(["form", "map", "--in", p, "--yes", "--no-vibrate"]), 0)
        j = json.loads(out.getvalue())
        self.assertEqual(j["mapping"]["fills"][0]["ref"], "f1")
        self.assertIn("api.x.ai", err.getvalue())
        self.assertNotIn("山田", err.getvalue())

    def test_map_rejects_non_schema(self):
        from termux_grok import cli
        with mock.patch("sys.stdin", io.StringIO("hello")), redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            cli.main(["form", "map", "--in", "-", "--yes"])
        self.assertIn("not form data", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
