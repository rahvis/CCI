#!/usr/bin/env python3
"""Teacher-forced candidate scorer.  Runs ON the confidential VM against the local vLLM server.

Standard library only; Python >= 3.10.  For every query it scores every candidate label with
vLLM's echoed prompt log-probabilities (``echo=True, max_tokens=0``) and appends one JSON line to
the output file.  No sampling is involved, so the output is a deterministic function of the model
weights, the prompt format and the inputs.

Design for a slow CPU box (no GPU is used anywhere in this project):
  * resumable      : ids already present in --out are skipped; a torn last line is trimmed;
  * anytime        : queries are processed in file order, which the data builder has shuffled,
                     so every prefix of the output is a uniform random sample of the pool;
  * stoppable      : create the file given by --stop-file to exit after the current queries;
  * small footprint: a few MB of RAM; the box has ~3 GiB available and runs a live service.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import sys
import time
import urllib.error
import urllib.request

try:  # package layout on the workstation
    from cilmon.scoring import build_prompt, span_logprob
except ImportError:  # flat layout on the VM
    from scoring import build_prompt, span_logprob  # type: ignore


def post(url: str, model: str, prompts: list, timeout: float) -> dict:
    body = json.dumps(
        {"model": model, "prompt": prompts, "max_tokens": 0, "echo": True, "logprobs": 1}
    ).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def score_chunk(args, qtext: str, label_idxs: list, labels: list):
    prompts, spans = [], []
    for j in label_idxs:
        p, s = build_prompt(args.fmt, qtext, labels[j])
        prompts.append(p)
        spans.append(s)
    data = None
    for attempt in range(4):
        try:
            data = post(args.url, args.model, prompts, args.timeout)
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
            if attempt == 3:
                raise RuntimeError(f"vLLM request failed after retries: {exc}") from exc
            time.sleep(3 * (attempt + 1) ** 2)
    choices = sorted(data["choices"], key=lambda c: c["index"])
    if len(choices) != len(prompts):
        raise RuntimeError("vLLM returned a different number of choices than prompts")
    out, total_tokens = [], 0
    for c, p, s in zip(choices, prompts, spans):
        lp = c["logprobs"]
        score, n = span_logprob(lp["tokens"], lp["token_logprobs"], p, s)
        out.append((score, n))
        total_tokens += len(lp["tokens"])
    return out, total_tokens


def trim_torn_line(path: str) -> None:
    """If the file does not end in a newline (killed mid-write), cut it back to the last one."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return
    with open(path, "rb+") as fh:
        data = fh.read()
        if data.endswith(b"\n"):
            return
        cut = data.rfind(b"\n")
        fh.truncate(cut + 1 if cut >= 0 else 0)


def probe(args, queries, labels) -> None:
    q = queries[0]
    print(f"probe query: {q['text']!r}  (format={args.fmt})")
    for j in range(min(3, len(labels))):
        prompt, span = build_prompt(args.fmt, q["text"], labels[j])
        d = post(args.url, args.model, [prompt], args.timeout)
        lp = d["choices"][0]["logprobs"]
        score, n = span_logprob(lp["tokens"], lp["token_logprobs"], prompt, span)
        print(f"\nlabel={labels[j]!r}\n prompt={prompt!r}\n span_start={span} scored_tokens={n} sum_lp={score:.4f}")
        print(" tokens   :", lp["tokens"])
        print(" text_off :", lp.get("text_offset"))
        print(" logprobs :", [None if v is None else round(v, 2) for v in lp["token_logprobs"]])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--queries", required=True, help="JSONL: id, text, kind, y, ...")
    ap.add_argument("--labels", required=True, help="JSON list of label strings")
    ap.add_argument("--fmt", required=True, choices=["direct", "channel", "channel_desc"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--url", default="http://127.0.0.1:8000/v1/completions")
    ap.add_argument("--model", default="gemma-1b")
    ap.add_argument("--batch", type=int, default=8, help="candidates per HTTP request")
    ap.add_argument("--parallel", type=int, default=3, help="concurrent HTTP requests")
    ap.add_argument("--window", type=int, default=2, help="queries in flight at once")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many NEW queries (0=all)")
    ap.add_argument("--time-budget-s", type=float, default=0.0, help="stop starting queries after this")
    ap.add_argument("--stop-file", default="STOP")
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--probe", action="store_true", help="print tokenisation/alignment and exit")
    args = ap.parse_args()

    labels = json.load(open(args.labels))
    queries = [json.loads(line) for line in open(args.queries) if line.strip()]
    if args.probe:
        probe(args, queries, labels)
        return 0

    trim_torn_line(args.out)
    done = set()
    if os.path.exists(args.out):
        for line in open(args.out):
            try:
                done.add(json.loads(line)["id"])
            except (json.JSONDecodeError, KeyError):
                pass
    pending = [q for q in queries if q["id"] not in done]
    if args.limit:
        pending = pending[: args.limit]
    K, B = len(labels), args.batch
    chunks = [list(range(i, min(i + B, K))) for i in range(0, K, B)]
    print(f"[scorer] fmt={args.fmt} K={K} queries={len(queries)} done={len(done)} "
          f"to_do={len(pending)} chunks/query={len(chunks)} parallel={args.parallel}", flush=True)

    t0, n_written, tok_total = time.time(), 0, 0
    it = iter(pending)
    inflight: dict = {}   # future -> (qid, chunk)
    accs: dict = {}       # qid -> accumulator
    exhausted = False

    def may_start() -> bool:
        if os.path.exists(args.stop_file):
            return False
        if args.time_budget_s and time.time() - t0 > args.time_budget_s:
            return False
        return True

    with cf.ThreadPoolExecutor(max_workers=args.parallel) as ex, open(args.out, "a") as out:
        def start_query() -> bool:
            nonlocal exhausted
            if exhausted or not may_start():
                return False
            q = next(it, None)
            if q is None:
                exhausted = True
                return False
            accs[q["id"]] = {"q": q, "left": len(chunks), "s": [None] * K, "n": [None] * K, "tok": 0}
            for ch in chunks:
                fut = ex.submit(score_chunk, args, q["text"], ch, labels)
                inflight[fut] = (q["id"], ch)
            return True

        while len(accs) < args.window and start_query():
            pass
        while inflight:
            finished, _ = cf.wait(list(inflight), return_when=cf.FIRST_COMPLETED)
            for fut in finished:
                qid, ch = inflight.pop(fut)
                res, ntok = fut.result()          # raises on failure: fail loudly, resume later
                acc = accs[qid]
                for j, (s, n) in zip(ch, res):
                    acc["s"][j], acc["n"][j] = round(s, 6), n
                acc["tok"] += ntok
                acc["left"] -= 1
                if acc["left"] == 0:
                    q = acc["q"]
                    rec = {"id": q["id"], "kind": q.get("kind"), "y": q.get("y"), "fmt": args.fmt,
                           "K": K, "s": acc["s"], "n": acc["n"], "tok": acc["tok"]}
                    out.write(json.dumps(rec, separators=(",", ":")) + "\n")
                    out.flush()
                    os.fsync(out.fileno())
                    tok_total += acc["tok"]
                    n_written += 1
                    del accs[qid]
                    if n_written % 10 == 0:
                        el = time.time() - t0
                        rate = tok_total / el
                        eta = (len(pending) - n_written) * el / n_written if not args.limit else 0
                        print(f"[scorer] {n_written}/{len(pending)} queries  {tok_total} tok  "
                              f"{rate:5.1f} tok/s  elapsed {el/60:6.1f} min  eta {eta/3600:5.2f} h", flush=True)
            while len(accs) < args.window and start_query():
                pass
    el = time.time() - t0
    print(f"[scorer] finished: wrote {n_written} queries, {tok_total} tokens, "
          f"{tok_total/max(el,1e-9):.1f} tok/s in {el/60:.1f} min "
          f"({'stopped early' if os.path.exists(args.stop_file) else 'complete or budget reached'})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
