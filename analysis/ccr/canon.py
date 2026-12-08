"""Canonical JSON identical to src/webapp/lib/ccr/canon.ts (sorted keys, no whitespace, integers only)."""
from __future__ import annotations

import hashlib
import json


def canon(v) -> str:
    def check(x):
        if isinstance(x, bool) or x is None or isinstance(x, str):
            return
        if isinstance(x, int):
            return
        if isinstance(x, (list, tuple)):
            for y in x:
                check(y)
            return
        if isinstance(x, dict):
            for y in x.values():
                check(y)
            return
        raise ValueError(f"canon: unsupported {type(x)}")
    check(v)
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(s: str | bytes) -> str:
    return hashlib.sha256(s.encode("utf-8") if isinstance(s, str) else s).hexdigest()
