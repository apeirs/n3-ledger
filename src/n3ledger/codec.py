"""Encoding helpers for Neo N3: addresses, script hashes and exact token amounts. Pure and offline."""

from __future__ import annotations

import base64
import hashlib
import string
from typing import Any

ADDRESS_VERSION = 0x35  # Neo N3 mainnet and testnet

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

# -- base58check addresses -----------------------------------------------------
def _b58encode(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    pad = len(data) - len(data.lstrip(b"\0"))
    return "1" * pad + out


def _b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        i = _B58.find(ch)
        if i < 0:
            raise ValueError(f"not a valid Neo N3 address: {s} (the character '{ch}' is never used in one)")
        n = n * 58 + i
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\0" * pad + body


def _checksum(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()[:4]


def le_to_hash(le: bytes) -> str:
    """20 little-endian bytes (as stored on chain) -> '0x…' big-endian script hash."""
    if len(le) != 20:
        raise ValueError("a script hash is 20 bytes")
    return "0x" + le[::-1].hex()


def hash_to_le(h: str) -> bytes:
    raw = bytes.fromhex(h[2:] if h.startswith("0x") else h)
    if len(raw) != 20:
        raise ValueError(f"not a 20-byte script hash: {h}")
    return raw[::-1]


def le_to_address(le: bytes, version: int = ADDRESS_VERSION) -> str:
    body = bytes([version]) + le
    return _b58encode(body + _checksum(body))


def address_to_le(addr: str, version: int = ADDRESS_VERSION) -> bytes:
    raw = _b58decode(addr)
    if len(raw) != 25 or raw[0] != version or _checksum(raw[:21]) != raw[21:]:
        raise ValueError(f"not a valid Neo N3 address: {addr}")
    return raw[1:21]


def to_hash(ref: str) -> str:
    """Accept '0x…' (big-endian) hash, bare hex, or an N… address; return '0x…'."""
    ref = ref.strip()
    if ref.startswith("N") and len(ref) == 34:
        return le_to_hash(address_to_le(ref))
    h = ref[2:] if ref.lower().startswith("0x") else ref
    if len(h) == 40 and set(h) <= set(string.hexdigits):
        return "0x" + h.lower()
    if ref.startswith("A") and len(ref) == 34:
        raise ValueError(f"{ref} looks like a Neo Legacy address; this reads Neo N3 accounts, whose addresses start with N")
    raise ValueError(f"not a script hash or address: {ref} (a Neo N3 address starts with N and has 34 characters)")


def to_address(ref: str) -> str:
    """Accept an N… address or a '0x…' script hash; return the N… address."""
    return le_to_address(hash_to_le(to_hash(ref)))


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def stack_value(item: dict[str, Any]) -> Any:
    """One RPC stack item as a Python value (enough for balanceOf, symbol, decimals)."""
    t, v = item.get("type"), item.get("value")
    if t == "Integer":
        return int(v)
    if t in ("ByteString", "Buffer"):
        raw = base64.b64decode(v or "")
        return raw
    if t == "Boolean":
        return bool(v)
    return v


def format_amount(raw: int, decimals: int) -> str:
    """Exact decimal string, no float rounding: 123456789, 8 -> '1.23456789'."""
    sign = "-" if raw < 0 else ""
    raw = abs(raw)
    if decimals <= 0:
        return f"{sign}{raw}"
    whole, frac = divmod(raw, 10**decimals)
    frac_s = str(frac).rjust(decimals, "0").rstrip("0")
    return f"{sign}{whole}" + (f".{frac_s}" if frac_s else "")


