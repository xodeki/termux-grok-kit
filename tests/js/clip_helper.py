"""What `termux-grok form clip` does with form data, without Grok: reads the copied form data on stdin,
maps it with the same fake answers as serve_helper.py, validates it and prints the signed payload."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from termux_grok import form  # noqa: E402

TOKEN = sys.argv[1]
WANT = {"お名前": ("set", "山田 太郎"), "電話番号": ("set", "090-1234-5678"), "都道府県": ("select", "東京(23区内)"),
        "メールアドレス": ("set", "taro@example.com"), "市区町村": ("set", "千代田区"), "郵便番号": ("set", "100-0001")}
PROFILE = "名前: 山田 太郎\n電話: 090-1234-5678\nメール: taro@example.com\n住所: 東京都千代田区千代田1-1\n郵便番号: 100-0001"
schema = form.looks_like_schema(sys.stdin.read())
assert schema, "not form data"
fills = [{"ref": f["ref"], "action": WANT[f["label"]][0], "value": WANT[f["label"]][1]}
         for f in schema["fields"] if f.get("label") in WANT]
v = form.validate(schema, {"fills": fills, "unmapped": []}, PROFILE)
sys.stdout.write(form.signed_code(TOKEN, mapping=v.mapping()))
