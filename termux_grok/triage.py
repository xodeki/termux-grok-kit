"""Mail triage with Grok: classify + summarise recent e-mails (Japanese or English output).

Privacy design:
  * Runs only when you invoke it; reads mail read-only (BODY.PEEK).
  * Digit runs of 4+ characters (one-time codes, card/phone/order numbers) are masked
    BEFORE anything leaves the device. Only sender, subject and the first ~600
    characters of the body are sent.
  * `--dry-run` prints the exact payload that would be sent and calls nothing.
"""
from __future__ import annotations

import re

from . import mail
from .grok import GrokClient, parse_json_reply

CATEGORIES = ["otp", "shipping", "security_alert", "receipt", "reservation", "promo", "other"]
MAX_BODY_CHARS = 600

INSTRUCTIONS = (
    "You triage a person's e-mail. For each numbered message return one JSON object. "
    "Reply with ONLY a JSON array, no prose. Each element: "
    '{"id": <int>, "category": one of ' + str(CATEGORIES) + ', "urgent": <bool>, '
    '"summary": "<one short sentence in {lang}>"}. '
    "Digits are masked as # on purpose; never try to guess them."
)


def mask_digits(text: str) -> str:
    """Replace every run of 4+ digits with ####."""
    return re.sub(r"\d{4,}", "####", text)


def clean_body(body: str) -> str:
    body = re.sub(r"https?://\S+", "<url>", body)
    body = re.sub(r"\s+", " ", body).strip()
    return mask_digits(body[:MAX_BODY_CHARS])


def build_prompt(messages: list[tuple[str, str, str]]) -> str:
    lines = []
    for i, (frm, subj, body) in enumerate(messages, 1):
        lines.append(f"[{i}] From: {mask_digits(frm)}\nSubject: {mask_digits(subj)}\nBody: {clean_body(body)}")
    return "\n\n".join(lines)


def triage(messages: list[tuple[str, str, str]], client: GrokClient, lang: str = "Japanese") -> list[dict]:
    reply = client.ask(build_prompt(messages), instructions=INSTRUCTIONS.replace("{lang}", lang),
                       max_output_tokens=1500)
    data = parse_json_reply(reply)
    if not isinstance(data, list):
        raise ValueError("expected a JSON array from the model")
    return data
