"""One place that turns output from subprocesses / rish into text.

Decoding is always UTF-8 with errors="replace": a byte that is not valid UTF-8
(e.g. 0xd0 from mixed encodings, or a multibyte character cut in half when
output goes through a tty or is truncated) becomes U+FFFD instead of raising
UnicodeDecodeError and losing the whole answer.
"""
from __future__ import annotations


def decode_output(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data).decode("utf-8", errors="replace")
    return str(data)
