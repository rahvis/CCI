"""Public, deterministic text normalisation (spec ``ccr-text/1``).

Applied identically to calibration data, test data and live user input so that the scored token
sequence never depends on typographic accidents. It is NOT a selection rule: it never drops an item.
"""
from __future__ import annotations

import re
import unicodedata

_TRANS = str.maketrans({
    "’": "'", "‘": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", "…": "...",
})


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).translate(_TRANS)
    return re.sub(r"\s+", " ", s).strip()
