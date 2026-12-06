# -*- coding: utf-8 -*-
"""Minimal bencode implementation (torrent files only)."""
from __future__ import annotations

from typing import Any


class BencodeError(ValueError):
    pass


def bdecode(data: bytes) -> Any:
    if not data:
        raise BencodeError("empty data")
    value, pos = _decode(data, 0, 0)
    if pos != len(data):
        raise BencodeError(f"trailing bytes: {len(data) - pos}")
    return value


def _decode(data: bytes, i: int, depth: int) -> tuple[Any, int]:
    if depth > 64:
        raise BencodeError("nesting too deep")
    if i >= len(data):
        raise BencodeError("unexpected end")
    c = data[i : i + 1]
    if c == b"i":
        end = data.find(b"e", i)
        if end < 0:
            raise BencodeError("unterminated integer")
        try:
            return int(data[i + 1 : end]), end + 1
        except ValueError as exc:
            raise BencodeError("invalid integer") from exc
    if c == b"l":
        i += 1
        out = []
        while data[i : i + 1] != b"e":
            v, i = _decode(data, i, depth + 1)
            out.append(v)
        return out, i + 1
    if c == b"d":
        i += 1
        out = {}
        while data[i : i + 1] != b"e":
            key, i = _decode(data, i, depth + 1)
            if not isinstance(key, bytes):
                raise BencodeError("dict key must be bytes")
            value, i = _decode(data, i, depth + 1)
            out[key] = value
        return out, i + 1
    if c.isdigit():
        colon = data.find(b":", i)
        if colon < 0:
            raise BencodeError("unterminated string length")
        try:
            n = int(data[i:colon])
        except ValueError as exc:
            raise BencodeError("invalid string length") from exc
        start = colon + 1
        end = start + n
        if end > len(data):
            raise BencodeError("string out of range")
        return data[start:end], end
    raise BencodeError(f"invalid token at {i}: {c!r}")


def bencode(obj: Any) -> bytes:
    if isinstance(obj, bool):
        raise BencodeError("booleans are not valid bencode values")
    if isinstance(obj, int):
        return b"i" + str(obj).encode() + b"e"
    if isinstance(obj, str):
        obj = obj.encode()
    if isinstance(obj, bytes):
        return str(len(obj)).encode() + b":" + obj
    if isinstance(obj, list):
        return b"l" + b"".join(bencode(v) for v in obj) + b"e"
    if isinstance(obj, dict):
        items = []
        for k, v in sorted(obj.items(), key=lambda kv: kv[0] if isinstance(kv[0], bytes) else str(kv[0]).encode()):
            if isinstance(k, str):
                k = k.encode()
            items.append(bencode(k) + bencode(v))
        return b"d" + b"".join(items) + b"e"
    raise BencodeError(f"cannot encode {type(obj)!r}")
