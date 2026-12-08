#!/usr/bin/env python3
"""Build the official-split task files. Usage: ccr_prepare_data.py RAW_DIR OUT_DIR"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import data, spec  # noqa: E402

if __name__ == "__main__":
    raw, out = Path(sys.argv[1]), Path(sys.argv[2])
    meta = data.write(raw, out, spec.load()["generic_label"])
    print({k: meta[k] for k in ("counts", "all_k_queries")})
