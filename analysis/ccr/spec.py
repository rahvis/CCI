"""Shared constants. The single source of truth is ``src/webapp/lib/ccr/spec.json`` so that the
TypeScript service and this analysis code can never disagree about the prompt, alpha or score."""
from __future__ import annotations

import json
import os
from pathlib import Path

_REL = Path("src") / "webapp" / "lib" / "ccr" / "spec.json"


def find_spec() -> Path:
    env = os.environ.get("CCR_SPEC")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / _REL
        if cand.exists():
            return cand
    raise FileNotFoundError("spec.json not found; set CCR_SPEC")


def load() -> dict:
    return json.loads(find_spec().read_text())
