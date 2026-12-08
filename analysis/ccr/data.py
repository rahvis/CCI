"""Official-split dataset construction for the CCR experiments (pure and deterministic).

CLINC150 (Larson et al., EMNLP-IJCNLP 2019; CC BY 3.0) ships balanced official splits:
train 100, val 20, test 30 queries per in-scope intent, plus native out-of-scope (OOS) queries.
Roles (fixed by ``PLAN``; nothing is tuned on ``test_*``):

  cal_val          the WHOLE official val split of the K known intents -> conformal calibration
  pool_train       the WHOLE official train split of the K known intents -> selection-attack pool
  dev_cal/dev_eval/dev_oos   disjoint slices of train / oos_val -> scorer gate (G1) and baseline tuning
  test_in          seeded subset of the official test split of the K known intents
  test_oos_native  seeded subset of the official native OOS test queries
  test_oos_unknown seeded subset of test queries of the 100 intents NOT in the label set

The only text processing is ``ccr.text.normalize`` (typographic punctuation, whitespace); no item is
ever dropped, so "calibrate on the whole official split" is literally true.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

from ccr.text import normalize

SEED = 20261129
PER_DOMAIN = 5
PLAN = {
    "dev_cal_per_intent": 20,
    "dev_eval_per_intent": 4,
    "cal_norm_per_intent": 6,      # subset of val that also gets ALL-K scores (normalised baselines)
    "test_in_per_intent": 20,
    "test_oos_native": 200,
    "test_oos_unknown_per_intent": 2,
}


def label_text(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip().lower()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_raw(raw: Path):
    data = json.loads((raw / "data_full.json").read_text())
    domains = json.loads((raw / "domains.json").read_text())
    return data, domains


def pick_known(domains: dict, seed: int = SEED, per_domain: int = PER_DOMAIN):
    """Same draw as the pilot pipeline (``random.Random('clinc150/<seed>')``, domains sorted)."""
    rng = random.Random(f"clinc150/{seed}")
    known: List[str] = []
    label_domain: Dict[str, str] = {}
    for dom in sorted(domains):
        pick = sorted(rng.sample(sorted(domains[dom]), per_domain))
        known += pick
        for p in pick:
            label_domain[p] = dom
    return known, label_domain


def _group(data: dict, split: str) -> Dict[str, List[tuple]]:
    out: Dict[str, List[tuple]] = defaultdict(list)
    for i, (t, y) in enumerate(data[split]):
        out[y].append((i, t))
    return out


def _round_robin(per_class: Dict[str, list], rng: random.Random) -> list:
    """Interleave classes so every prefix is class balanced (anytime property)."""
    classes = sorted(per_class)
    lists = {c: list(per_class[c]) for c in classes}
    for c in classes:
        rng.shuffle(lists[c])
    out, r = [], 0
    while any(r < len(lists[c]) for c in classes):
        order = [c for c in classes if r < len(lists[c])]
        rng.shuffle(order)
        out += [lists[c][r] for c in order]
        r += 1
    return out


def build(raw: Path, seed: int = SEED) -> dict:
    data, domains = load_raw(raw)
    known, label_domain = pick_known(domains, seed)
    y_of = {n: j for j, n in enumerate(known)}
    K = len(known)
    known_set = set(known)
    all_intents = sorted({y for s in ("train", "val", "test") for _, y in data[s]})
    unknown = [i for i in all_intents if i not in known_set]
    rng = random.Random(f"ccr/{seed}")

    def rec(split: str, i: int, text: str, intent: str, kind: str, cands=None, **extra) -> dict:
        r = {"id": f"clinc150:{split}:{i}", "text": normalize(text), "kind": kind,
             "y": y_of.get(intent, -1) if kind == "in" else -1, "gold": intent, "src": f"{split}:{i}"}
        if cands is not None:
            r["cands"] = cands
        r.update(extra)
        return r

    tasks: Dict[str, list] = {}
    tr, va, te = _group(data, "train"), _group(data, "val"), _group(data, "test")

    # ---- dev_cal / dev_eval: disjoint slices of the official train split -----------------------------
    name_by_idx_tr = {i: n for n in known for i, _ in tr[n]}
    dev_cal_by, dev_eval_by = {}, {}
    for name in known:
        items = list(tr[name])
        rng.shuffle(items)
        nc, ne = PLAN["dev_cal_per_intent"], PLAN["dev_eval_per_intent"]
        dev_cal_by[name], dev_eval_by[name] = items[:nc], items[nc:nc + ne]
    dc = _round_robin(dev_cal_by, rng)
    de = _round_robin(dev_eval_by, rng)
    tasks["dev_cal"] = [rec("train", i, t, name_by_idx_tr[i], "in", cands=[y_of[name_by_idx_tr[i]], K])
                        for i, t in dc]
    tasks["dev_eval"] = [rec("train", i, t, name_by_idx_tr[i], "in") for i, t in de]
    oos_val = [rec("oos_val", i, t, "oos", "oos_native") for i, (t, _) in enumerate(data["oos_val"])]
    tasks["dev_oos"] = oos_val

    # ---- cal_val: the whole official val split of the known intents ----------------------------------
    norm_ids = set()
    for name in known:
        ids = sorted(i for i, _ in va[name])
        norm_ids |= {(name, i) for i in rng.sample(ids, PLAN["cal_norm_per_intent"])}
    cal_items = _round_robin({n: va[n] for n in known}, rng)
    name_by_idx = {i: n for n in known for i, _ in va[n]}
    cal = []
    for i, t in cal_items:
        n = name_by_idx[i]
        is_norm = (n, i) in norm_ids
        cal.append(rec("val", i, t, n, "in", cands=None if is_norm else [y_of[n], K], norm=is_norm))
    cal.sort(key=lambda r: not r["norm"])   # all-K (normalised-baseline) points first
    tasks["cal_val"] = cal

    # ---- pool_train: the whole official train split of the known intents -----------------------------
    pool_items = _round_robin({n: tr[n] for n in known}, rng)
    tasks["pool_train"] = [rec("train", i, t, name_by_idx_tr[i], "in", cands=[y_of[name_by_idx_tr[i]], K])
                           for i, t in pool_items]

    # ---- test sets ---------------------------------------------------------------------------------
    pick = {n: rng.sample(te[n], PLAN["test_in_per_intent"]) for n in known}
    ti = _round_robin(pick, rng)
    name_by_idx_te = {i: n for n in known for i, _ in te[n]}
    tasks["test_in"] = [rec("test", i, t, name_by_idx_te[i], "in") for i, t in ti]
    oos_all = list(enumerate(data["oos_test"]))
    rng.shuffle(oos_all)
    tasks["test_oos_native"] = [rec("oos_test", i, t, "oos", "oos_native")
                                for i, (t, _) in oos_all[:PLAN["test_oos_native"]]]
    pick_u = {n: rng.sample(te[n], PLAN["test_oos_unknown_per_intent"]) for n in unknown}
    tu = _round_robin(pick_u, rng)
    name_by_idx_unk = {i: n for n in unknown for i, _ in te[n]}
    tasks["test_oos_unknown"] = [rec("test", i, t, name_by_idx_unk[i], "oos_unknown") for i, t in tu]

    labels = [label_text(n) for n in known]
    if len(set(labels)) != K:
        raise ValueError("label texts are not unique")
    intents = [{"id": j, "name": n, "label": labels[j], "domain": label_domain[n]} for j, n in enumerate(known)]
    return {"tasks": tasks, "labels": labels, "intents": intents, "known": known, "unknown": unknown,
            "label_domain": label_domain, "domains": sorted(domains), "K": K}


def write(raw: Path, out: Path, generic_label: str, seed: int = SEED) -> dict:
    b = build(raw, seed)
    (out / "tasks").mkdir(parents=True, exist_ok=True)
    for name, rows in b["tasks"].items():
        with open(out / "tasks" / f"{name}.jsonl", "w") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    (out / "labels.json").write_text(json.dumps(b["labels"], indent=1))
    (out / "scoring_labels.json").write_text(json.dumps(b["labels"] + [generic_label], indent=1))
    (out / "intents.json").write_text(json.dumps(b["intents"], indent=1, ensure_ascii=False))
    meta = {
        "dataset": "clinc150", "seed": seed, "plan": PLAN, "k_known": b["K"], "generic_label": generic_label,
        "license": "CC BY 3.0 Unported (clinc/oos-eval repository LICENSE)",
        "source": "https://github.com/clinc/oos-eval",
        "counts": {k: len(v) for k, v in b["tasks"].items()},
        "all_k_queries": {k: sum(1 for r in v if "cands" not in r) for k, v in b["tasks"].items()},
        "known_intents": b["known"], "unknown_intents": b["unknown"], "label_domain": b["label_domain"],
        "raw_sha256": {p.name: sha256_file(p) for p in sorted(raw.iterdir()) if p.is_file()},
        "task_sha256": {f"{k}.jsonl": sha256_file(out / "tasks" / f"{k}.jsonl") for k in b["tasks"]},
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    return meta


# ================================================================================================
# Plan B: ten domain banks of K = 15 intents (used when the K = 50 design gate fails)
# ================================================================================================
BANK_PLAN = {
    "dev_cal_per_intent": 20, "dev_eval_per_intent": 3, "dev_oos": 40, "cal_norm_per_intent": 6,
    "test_in_per_intent": 15, "test_oos_native": 60, "test_oos_unknown": 60,
}
DEV_BANKS = ("banking", "travel")
POOL_BANKS = ("banking", "credit_cards", "travel")


def build_banks(raw: Path, seed: int = SEED) -> dict:
    """One bank per CLINC150 domain: its 15 intents are the label set; the whole official val split of
    those intents calibrates; OOS = native OOS queries and queries of the other domains' intents."""
    data, domains = load_raw(raw)
    rng = random.Random(f"ccr-banks/{seed}")
    tr, va, te = _group(data, "train"), _group(data, "val"), _group(data, "test")
    oos_test = list(enumerate(data["oos_test"]))
    oos_val = list(enumerate(data["oos_val"]))
    rng.shuffle(oos_test)
    rng.shuffle(oos_val)
    doms = sorted(domains)
    out: Dict[str, dict] = {}
    for bi, dom in enumerate(doms):
        intents = sorted(domains[dom])
        K = len(intents)
        if K != 15:
            raise ValueError(f"domain {dom} has {K} intents")
        y_of = {n: j for j, n in enumerate(intents)}
        labels = [label_text(n) for n in intents]
        if len(set(labels)) != K:
            raise ValueError("label texts are not unique")
        others = [n for d2 in doms if d2 != dom for n in domains[d2]]

        def rec(split, i, text, intent, kind, cands=None, **extra):
            r = {"id": f"clinc150:{split}:{i}", "text": normalize(text), "kind": kind,
                 "y": y_of.get(intent, -1) if kind == "in" else -1, "gold": intent, "src": f"{split}:{i}"}
            if cands is not None:
                r["cands"] = cands
            r.update(extra)
            return r

        tasks: Dict[str, list] = {}
        # calibration: the WHOLE official val split of the bank's intents
        name_by_idx = {i: n for n in intents for i, _ in va[n]}
        norm = set()
        for n in intents:
            ids = sorted(i for i, _ in va[n])
            norm |= {(n, i) for i in rng.sample(ids, BANK_PLAN["cal_norm_per_intent"])}
        cal = []
        for i, t in _round_robin({n: va[n] for n in intents}, rng):
            n = name_by_idx[i]
            is_norm = (n, i) in norm
            cal.append(rec("val", i, t, n, "in", cands=None if is_norm else [y_of[n], K], norm=is_norm))
        cal.sort(key=lambda r: not r["norm"])
        tasks["cal_val"] = cal
        # in-scope test: seeded subset of the official test split
        pick = {n: rng.sample(te[n], BANK_PLAN["test_in_per_intent"]) for n in intents}
        name_te = {i: n for n in intents for i, _ in te[n]}
        tasks["test_in"] = [rec("test", i, t, name_te[i], "in") for i, t in _round_robin(pick, rng)]
        # native OOS: a disjoint chunk of the shuffled official OOS test queries per bank
        nn = BANK_PLAN["test_oos_native"]
        tasks["test_oos_native"] = [rec("oos_test", i, t, "oos", "oos_native") for i, (t, _) in oos_test[bi * nn:(bi + 1) * nn]]
        # unknown-intent OOS: test queries of the other 135 intents
        pool_u = [(n, i, t) for n in others for i, t in te[n]]
        pool_u.sort(key=lambda x: (x[0], x[1]))
        rng.shuffle(pool_u)
        tasks["test_oos_unknown"] = [rec("test", i, t, n, "oos_unknown") for n, i, t in pool_u[:BANK_PLAN["test_oos_unknown"]]]
        if dom in DEV_BANKS:
            name_tr = {i: n for n in intents for i, _ in tr[n]}
            cal_by, ev_by = {}, {}
            for n in intents:
                items = list(tr[n])
                rng.shuffle(items)
                nc, ne = BANK_PLAN["dev_cal_per_intent"], BANK_PLAN["dev_eval_per_intent"]
                cal_by[n], ev_by[n] = items[:nc], items[nc:nc + ne]
            tasks["dev_cal"] = [rec("train", i, t, name_tr[i], "in", cands=[y_of[name_tr[i]], K]) for i, t in _round_robin(cal_by, rng)]
            tasks["dev_eval"] = [rec("train", i, t, name_tr[i], "in") for i, t in _round_robin(ev_by, rng)]
            dn = BANK_PLAN["dev_oos"]
            k = DEV_BANKS.index(dom)
            tasks["dev_oos"] = [rec("oos_val", i, t, "oos", "oos_native") for i, (t, _) in oos_val[k * dn:(k + 1) * dn]]
        if dom in POOL_BANKS:
            name_tr = {i: n for n in intents for i, _ in tr[n]}
            tasks["pool_train"] = [rec("train", i, t, name_tr[i], "in", cands=[y_of[name_tr[i]], K])
                                   for i, t in _round_robin({n: tr[n] for n in intents}, rng)]
        out[dom] = {"tasks": tasks, "labels": labels, "intents": [{"id": j, "name": n, "label": labels[j], "domain": dom} for j, n in enumerate(intents)],
                    "K": K}
    return {"banks": out, "domains": doms}


def write_banks(raw: Path, out: Path, generic_label: str, seed: int = SEED) -> dict:
    b = build_banks(raw, seed)
    meta = {"dataset": "clinc150", "design": "domain-banks", "seed": seed, "plan": BANK_PLAN, "dev_banks": list(DEV_BANKS),
            "pool_banks": list(POOL_BANKS), "generic_label": generic_label, "license": "CC BY 3.0 Unported (clinc/oos-eval repository LICENSE)",
            "source": "https://github.com/clinc/oos-eval", "raw_sha256": {p.name: sha256_file(p) for p in sorted(raw.iterdir()) if p.is_file()},
            "banks": {}}
    for dom, bk in b["banks"].items():
        d = out / dom
        (d / "tasks").mkdir(parents=True, exist_ok=True)
        for name, rows in bk["tasks"].items():
            with open(d / "tasks" / f"{name}.jsonl", "w") as fh:
                for r in rows:
                    fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
        (d / "labels.json").write_text(json.dumps(bk["labels"], indent=1))
        (d / "scoring_labels.json").write_text(json.dumps(bk["labels"] + [generic_label], indent=1))
        (d / "intents.json").write_text(json.dumps(bk["intents"], indent=1, ensure_ascii=False))
        meta["banks"][dom] = {"K": bk["K"], "counts": {k: len(v) for k, v in bk["tasks"].items()},
                              "all_k_queries": {k: sum(1 for r in v if "cands" not in r) for k, v in bk["tasks"].items()},
                              "task_sha256": {f"{k}.jsonl": sha256_file(d / "tasks" / f"{k}.jsonl") for k in bk["tasks"]}}
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    return meta
