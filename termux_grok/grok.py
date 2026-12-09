"""Minimal client for the xAI (Grok) API using only the Python standard library.

Uses the Responses endpoint: POST {base}/v1/responses
(`form` uses POST {base}/v1/chat/completions with a strict JSON schema, see chat_json)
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
# `screen do` runs many small vision calls, so it defaults to a faster model:
# grok-4.3 accepts images and is the only Grok 4.x model whose reasoning can be
# switched off (reasoning.effort = "none"). Override with --model or XAI_DO_MODEL.
# (XAI_MODEL is deliberately not used here: it usually holds the slower default.)
DO_DEFAULT_MODEL = "grok-4.3"


def default_reasoning_effort(model: str) -> str | None:
    """Lowest sensible reasoning effort for a model, or None to send nothing.

    * grok-4.3: "none" (reasoning off; docs: the only model that accepts it)
    * grok-4.5 / 4.6 / 4.7: "low" (reasoning cannot be disabled)
    * everything else (e.g. grok-4.20 non-reasoning): nothing, the API would reject it
    """
    m = (model or "").lower()
    if m.startswith("grok-4.3"):
        return "none"
    if m.startswith(("grok-4.5", "grok-4.6", "grok-4.7")):
        return "low"
    return None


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
                      max_output_tokens: int | None = 1024,
                      reasoning_effort: str | None = None) -> dict:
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
        if reasoning_effort:
            payload["reasoning"] = {"effort": reasoning_effort}
        return payload

    # -- transport ----------------------------------------------------------
    def _post(self, payload: dict, path: str = "/v1/responses") -> dict:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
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
        try:
            return self.extract_text(self._post(self.build_payload(prompt, **kw)))
        except GrokError as e:
            # A model that rejects the reasoning setting: retry once without it.
            msg = str(e).lower()
            if kw.get("reasoning_effort") and "http 400" in msg and "reasoning" in msg:
                kw = dict(kw, reasoning_effort=None)
                return self.extract_text(self._post(self.build_payload(prompt, **kw)))
            raise


    # -- structured output (chat completions) ---------------------------------
    def build_chat_payload(self, messages: list[dict], schema: dict, name: str = "result",
                           reasoning_effort: str | None = None,
                           max_tokens: int | None = 4096) -> dict:
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": name, "strict": True, "schema": schema}},
        }
        if max_tokens:
            payload["max_completion_tokens"] = max_tokens
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        return payload

    def chat_json(self, messages: list[dict], schema: dict, name: str = "result", **kw):
        """POST /v1/chat/completions with response_format json_schema (strict); returns the parsed
        JSON object. The schema only fixes the shape: callers must still validate the content."""
        def once(k):
            resp = self._post(self.build_chat_payload(messages, schema, name, **k), "/v1/chat/completions")
            try:
                msg = resp["choices"][0]["message"]
            except (KeyError, IndexError, TypeError):
                raise GrokError("no choices in response")
            if msg.get("refusal"):
                raise GrokError(f"model refused: {str(msg['refusal'])[:200]}")
            text = msg.get("content")
            if not isinstance(text, str) or not text.strip():
                raise GrokError("empty response")
            try:
                return parse_json_reply(text)
            except ValueError:
                raise GrokError("response is not valid JSON")
        try:
            return once(kw)
        except GrokError as e:
            msg = str(e).lower()
            if kw.get("reasoning_effort") and "http 400" in msg and "reasoning" in msg:
                return once(dict(kw, reasoning_effort=None))
            raise


def parse_json_reply(text: str):
    """Models sometimes wrap JSON in ```fences```; strip them and parse."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    return json.loads(t)
