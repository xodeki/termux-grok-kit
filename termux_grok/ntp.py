"""Tiny SNTP client: how far is this device's clock from real time?"""
from __future__ import annotations

import socket
import struct
import time

NTP_UNIX_DELTA = 2208988800  # seconds between 1900-01-01 and 1970-01-01
DEFAULT_SERVERS = ("ntp.nict.jp", "time.google.com", "pool.ntp.org")


def parse_ntp_reply(msg: bytes) -> float:
    """Return the server transmit timestamp (unix seconds) from a 48-byte SNTP reply."""
    if len(msg) < 48:
        raise ValueError("short NTP reply")
    words = struct.unpack("!12I", msg[:48])
    return words[10] + words[11] / 2**32 - NTP_UNIX_DELTA


def get_offset(servers=DEFAULT_SERVERS, timeout: float = 2.0):
    """Return (offset_seconds, server). offset = true_time - local_time."""
    for srv in servers:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(timeout)
                t1 = time.time()
                s.sendto(b"\x1b" + 47 * b"\0", (srv, 123))
                msg, _ = s.recvfrom(1024)
                t4 = time.time()
            return parse_ntp_reply(msg) - (t1 + t4) / 2.0, srv
        except (OSError, ValueError):
            continue
    raise RuntimeError("no NTP server reachable")
