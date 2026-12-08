#!/usr/bin/env python3
"""Record the SHA-256 of the pre-registered plan + analysis code + data manifests BEFORE test scoring.
Usage: ccr_freeze.py OUT.sha256"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import spec  # noqa: E402
from ccr.io import sha256_files  # noqa: E402

SRC = Path(__file__).resolve().parents[1]
WS = SRC.parent
files = sorted(list((SRC / "ccr").glob("*.py")) + list((SRC / "scripts").glob("ccr_*.py")) + list((SRC / "scripts").glob("ccr_*.sh")) +
               [SRC / "PREREGISTRATION_CCR.md", SRC / "PREREGISTRATION_CCR_ADDENDUM_BANKS.md", spec.find_spec(),
                WS / "data" / "ccr_banks" / "meta.json", WS / "data" / "ccr" / "meta.json"])
files = [f for f in files if f.exists()]
digest = sha256_files(files)
Path(sys.argv[1]).write_text(f"{digest}  bundle of {len(files)} files (plan, analysis code, spec, data manifests)\n" +
                            "".join(f"  {f.relative_to(WS.parent)}\n" for f in files))
print(digest, len(files), "files")
