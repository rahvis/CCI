import json
import os
from pathlib import Path

import pytest

from ccr import data
from ccr.text import normalize

CANDIDATES = [Path(os.environ["CCR_RAW"])] if os.environ.get("CCR_RAW") else []
HERE = Path(__file__).resolve()
for up in HERE.parents:
    for rel in ("data/raw/clinc150", "data/clinc150/raw"):
        if (up / rel / "data_full.json").exists():
            CANDIDATES.append(up / rel)
RAW = CANDIDATES[0] if CANDIDATES else None
pytestmark = pytest.mark.skipif(RAW is None, reason="raw CLINC150 not present")


def test_text_normalisation_is_total_and_idempotent():
    assert normalize("what’s  the\tname ") == "what's the name"
    assert normalize(normalize("it’s “fine” – ok…")) == 'it\'s "fine" - ok...'


def test_known_intents_are_stable_and_balanced():
    d, dom = data.load_raw(RAW)
    known, ld = data.pick_known(dom)
    assert len(known) == 50 and len(set(known)) == 50
    from collections import Counter
    assert set(Counter(ld.values()).values()) == {5}
    assert known[:5] == sorted(known[:5])


def test_build_is_deterministic_disjoint_and_complete():
    b1, b2 = data.build(RAW), data.build(RAW)
    assert b1["tasks"] == b2["tasks"]
    t = b1["tasks"]
    ids = {k: {r["id"] for r in v} for k, v in t.items()}
    assert len(t["cal_val"]) == 1000 and len(t["pool_train"]) == 5000
    assert not ids["cal_val"] & (ids["test_in"] | ids["test_oos_unknown"])
    assert not (ids["dev_cal"] | ids["dev_eval"]) & ids["test_in"]
    assert not ids["dev_cal"] & ids["dev_eval"]
    assert not ids["test_oos_unknown"] & ids["test_in"]
    # calibration is the WHOLE official val split of the known intents: 20 per intent
    from collections import Counter
    assert set(Counter(r["y"] for r in t["cal_val"]).values()) == {20}
    assert set(Counter(r["y"] for r in t["pool_train"]).values()) == {100}
    assert set(Counter(r["y"] for r in t["test_in"]).values()) == {20}
    unk = set(b1["unknown"])
    assert all(r["gold"] in unk for r in t["test_oos_unknown"])
    for r in t["cal_val"] + t["dev_cal"] + t["pool_train"]:
        assert "cands" in r or r.get("norm")
        if "cands" in r:
            assert r["cands"] == [r["y"], 50]
    assert sum(1 for r in t["cal_val"] if r.get("norm")) == 300
    # class-balanced prefixes (anytime property)
    first = [r["y"] for r in t["test_in"][:50]]
    assert len(set(first)) >= 40


def _find(rel_options):
    here = Path(__file__).resolve()
    for up in here.parents:
        for rel in rel_options:
            if (up / rel).exists():
                return up / rel
    return None


def test_service_assets_equal_the_released_data():
    """The service's calibration pool and intent list must be byte-identical to the released task files."""
    from ccr import spec as _spec
    bank = _spec.load()["bank"]
    svc_cal = _find(["src/webapp/calibration/ccr/cal_val.jsonl"])
    svc_intents = _find(["src/webapp/lib/ccr/intents.json"])
    data_cal = _find([f"data/ccr_banks/{bank}/tasks/cal_val.jsonl", f"data/clinc150/banks/{bank}/tasks/cal_val.jsonl"])
    data_intents = _find([f"data/ccr_banks/{bank}/intents.json", f"data/clinc150/banks/{bank}/intents.json"])
    if not (svc_cal and data_cal and svc_intents and data_intents):
        pytest.skip("service or data copy not present")
    assert svc_cal.read_bytes() == data_cal.read_bytes()
    assert json.loads(svc_intents.read_text()) == json.loads(data_intents.read_text())
    pool = json.loads((svc_cal.parent / "pool.json").read_text())
    raw = _find(["data/raw/clinc150/data_full.json", "data/clinc150/raw/data_full.json"])
    import hashlib
    assert pool["raw_sha256"] == hashlib.sha256(raw.read_bytes()).hexdigest()
    rows = [json.loads(l) for l in svc_cal.read_text().splitlines() if l.strip()]
    from collections import Counter
    assert len(rows) == 300 and set(Counter(r["y"] for r in rows).values()) == {20}


def test_spec_is_consistent():
    from ccr import spec
    s = spec.load()
    assert s["alpha_num"] / s["alpha_den"] == s["alpha"]
    from ccr.scoring import build_prompt
    p, start = build_prompt("channel", "q", "lbl")
    assert s["prompt"]["head"].replace("{label}", "lbl") == p[:start]
    assert s["prompt"]["joiner"] == p[start:start + 1]
