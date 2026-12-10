#!/usr/bin/env python3
"""Spot-check an audited run on YOUR OWN model server: re-score a seeded sample of the logged prompts and compare the log-probabilities.

    python tools/audit/spotcheck.py RUN_DIR --url http://127.0.0.1:8000/v1/completions [--model gemma-1b] [--n 24] [--salt TEXT] [--tol 5e-3]

You need a vLLM (or compatible) server with Gemma-3-1B-it in float32 that answers ``echo=true, logprobs=1`` completions requests. The sample is drawn
with a seed derived from the final chain head of the run and a RANDOM salt that is chosen when you start the check (and printed, so you can repeat it),
so the operator could not have known in advance which prompts you would check. The chain is verified first (hashes and links), so you do not
sample from a log that was edited. Each logged prompt is sent again (alone, so batch composition differs from the original run), the sum of the token log-probabilities over the
scored span is recomputed and compared with the logged one. Different hardware gives slightly different float32 rounding: the default tolerance is 5e-3
on a sum of about 15 log-probabilities; on the operator's machine the differences are around 1e-5 or exactly zero.

Standard library only. Exit code 0 if every sampled prompt agrees within the tolerance.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import re
import sys
import urllib.request
from pathlib import Path

SEG = re.compile(r"^events-(\d{4})-.*\.jsonl(\.gz)?$")


def records(run: Path):
    files = {}
    for p in (run / "chain").iterdir():
        m = SEG.match(p.name)
        if m and (int(m.group(1)) not in files or p.name.endswith(".gz")):
            files[int(m.group(1))] = p
    for i in sorted(files):
        p = files[i]
        data = gzip.decompress(p.read_bytes()) if p.name.endswith(".gz") else p.read_bytes()
        for line in data.split(b"\n"):
            if line:
                yield json.loads(line)


def span_logprob(tokens, lps, prompt, start):
    toks, lps = list(tokens), list(lps)
    if toks and toks[0] == "<bos>":
        toks, lps = toks[1:], lps[1:]
    if "".join(toks) != prompt:
        raise ValueError("the server's tokens do not reproduce the prompt")
    pos, si = 0, None
    for i, t in enumerate(toks):
        if pos == start:
            si = i
            break
        if pos > start:
            break
        pos += len(t)
    if si is None:
        raise ValueError("no token boundary at the span start")
    seg = lps[si:]
    if not seg or any(v is None for v in seg):
        raise ValueError("empty span or missing log-prob")
    return float(sum(seg)), len(seg)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("run", type=Path)
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", default="gemma-1b")
    ap.add_argument("--n", type=int, default=24)
    ap.add_argument("--salt", default=None, help="default: random, printed")
    ap.add_argument("--tol", type=float, default=5e-3)
    a = ap.parse_args()
    recs = list(records(a.run))
    prev = "0" * 64
    for r in recs:                                         # the chain must be intact before anything is sampled from it
        body = {k: v for k, v in r.items() if k != "hash"}
        if r["prev"] != prev or hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest() != r["hash"]:
            print(f"the chain is broken at seq {r['seq']}: refusing to sample from it")
            return 2
        prev = r["hash"]
    head = recs[-1]["hash"]
    if a.salt is None:
        import secrets
        a.salt = secrets.token_hex(8)
    prompts = [(r["seq"], j, pr) for r in recs if r["type"] == "req" and not r["d"]["job"].startswith("replay/") for j, pr in enumerate(r["d"]["prompts"])]
    rnd = random.Random(int(hashlib.sha256((head + a.salt).encode()).hexdigest(), 16))
    pick = rnd.sample(prompts, min(a.n, len(prompts)))
    print(f"{len(prompts)} logged prompts (chain intact, {len(recs)} records); sampling {len(pick)} with seed = sha256(final head {head[:16]}... + salt {a.salt!r}); repeat with --salt {a.salt}")
    worst, bad = 0.0, 0
    for seq, j, pr in pick:
        body = json.dumps({"model": a.model, "prompt": [pr["text"]], "max_tokens": 0, "echo": True, "logprobs": 1}).encode()
        req = urllib.request.Request(a.url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            lp = json.loads(r.read())["choices"][0]["logprobs"]
        s, n = span_logprob(lp["tokens"], lp["token_logprobs"], pr["text"], pr["span_start"])
        d = abs(s - pr["span_sum"])
        worst = max(worst, d)
        ok = n == pr["span_n"] and d <= a.tol
        bad += not ok
        print(f"  seq {seq:6d}  logged {pr['span_sum']:+.6f}  now {s:+.6f}  |diff| {d:.2e}  tokens {n}/{pr['span_n']}  {'ok' if ok else 'DIFFERS'}  {pr['text'][:48]!r}")
    print(f"max |difference| {worst:.2e} over {len(pick)} prompts; {bad} outside the tolerance {a.tol}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
