"""Minimal client for the xAI (Grok) API using only the Python standard library.

Uses the Responses endpoint: POST {base}/v1/responses
Docs: https://docs.x.ai/docs/api-reference

The API key is read from the XAI_API_KEY environment variable and is never
written to disk or logged by this package.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.x.ai"
DEFAULT_MODEL = "grok-4.7"  # override with XAI_MODEL; see https://docs.x.ai/docs/models


class GrokError(RuntimeError):
    pass


class GrokClient:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None, timeout: float = 60.0, retries: int = 2) -> None:
        self.api_key = api_key or os.environ.get("XAI_API_KEY", "")
        if not self.api_key:
            raise GrokError("XAI_API_KEY is not set (get a key at https://console.x.ai)")
        self.model = model or os.environ.get("XAI_MODEL", DEFAULT_MODEL)
        self.base_url = (base_url or os.environ.get("XAI_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.timeout = timeout
        self.retries = retries

    # -- request building -------------------------------------------------
    def build_payload(self, prompt: str, instructions: str | None = None,
                      images: list[bytes] | None = None, image_mime: str = "image/png",
                      max_output_tokens: int | None = 1024) -> dict:
        content: list[dict] = [{"type": "input_text", "text": prompt}]
        for img in images or []:
            b64 = base64.b64encode(img).decode()
            content.append({"type": "input_image", "image_url": f"data:{image_mime};base64,{b64}"})
        payload: dict = {
            "model": self.model,
            "input": [{"role": "user", "content": content}],
        }
        if instructions:
            payload["instructions"] = instructions
        if max_output_tokens:
            payload["max_output_tokens"] = max_output_tokens
        return payload

    # -- transport ----------------------------------------------------------
    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}/v1/responses",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                body = e.read()[:300].decode("utf-8", "replace")
                last = GrokError(f"HTTP {e.code}: {body}")
                if e.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError) as e:
                last = GrokError(f"network error: {e}")
            time.sleep(1.5 * (attempt + 1))
        raise last or GrokError("request failed")

    @staticmethod
    def extract_text(resp: dict) -> str:
        """Collect assistant text from a Responses-API reply."""
        if isinstance(resp.get("output_text"), str):
            return resp["output_text"]
        parts = []
        for item in resp.get("output", []):
            if item.get("type") == "message":
                for c in item.get("content", []):
                    if c.get("type") == "output_text":
                        parts.append(c.get("text", ""))
        if not parts:
            raise GrokError("no text in response")
        return "".join(parts)

    def ask(self, prompt: str, **kw) -> str:
        return self.extract_text(self._post(self.build_payload(prompt, **kw)))


def parse_json_reply(text: str):
    """Models sometimes wrap JSON in ```fences```; strip them and parse."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    return json.loads(t)
