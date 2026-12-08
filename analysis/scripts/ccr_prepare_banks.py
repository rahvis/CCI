#!/usr/bin/env python3
"""Build the domain-bank task files (Plan B). Usage: ccr_prepare_banks.py RAW_DIR OUT_DIR"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import data, spec  # noqa: E402

if __name__ == "__main__":
    meta = data.write_banks(Path(sys.argv[1]), Path(sys.argv[2]), spec.load()["generic_label"])
    for d, m in meta["banks"].items():
        print(d, m["counts"])
