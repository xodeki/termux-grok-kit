"""Starts the real `form serve` handler on a random localhost port with a fake mapper (no Grok call).
Prints {"port":..,"token":..} on stdout and runs until stdin is closed. Used by tests/js/loader.test.js."""
import json
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from termux_grok import form  # noqa: E402

TOKEN = "J" * 32
WANT = {"お名前": ("set", "山田 太郎"), "電話番号": ("set", "090-1234-5678"), "都道府県": ("select", "東京(23区内)"),
        "メールアドレス": ("set", "taro@example.com"), "メールアドレス（確認用）": ("set", "taro@example.com"),
        "市区町村": ("set", "千代田区"), "それ以降の住所": ("set", "千代田1-1"), "郵便番号": ("set", "100-0001")}
PROFILE = "名前: 山田 太郎\n電話: 090-1234-5678\nメール: taro@example.com\n住所: 東京都千代田区千代田1-1\n郵便番号: 100-0001"
CALLS = []


def mapper(schema):
    CALLS.append(len(schema["fields"]))
    fills = [{"ref": f["ref"], "action": WANT[f["label"]][0], "value": WANT[f["label"]][1]}
             for f in schema["fields"] if f.get("label") in WANT]
    return form.validate(schema, {"fills": fills, "unmapped": []}, PROFILE, "市区町村 (city): 千代田区")


srv = form.FormServer(0, TOKEN, mapper, log=lambda s: None)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print(json.dumps({"port": srv.port, "token": TOKEN}), flush=True)
sys.stdin.read()
srv.shutdown()
