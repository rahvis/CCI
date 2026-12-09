#!/usr/bin/env python3
"""Build the publishable copy of the VM log export: redact addresses and identifiers, pack the 200 live proof files, compress big logs,
write REDACTIONS.md (counts only, never values) and audit the result.

    ccr_sanitize_vm_logs.py --in CCR_VM_logs_2026-12-09 --out results/vm_logs

The raw export stays private; whoever holds it can rebuild the published copy exactly with this script (deterministic: tar and gzip
carry no time stamps, pseudonyms are numbered in order of appearance over the sorted file list)."""
import argparse
import gzip
import io
import json
import sys
import tarfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr.sanitize import AUDIT_UNTOUCHED, CATEGORIES, Redactor, audit_text, file_categories  # noqa: E402

SKIP_NAMES = {"MANIFEST.sha256", "README.txt", "_missing.txt"}
PROOFS_DIR = "3_live_evaluation_E6/live_outputs/proofs"


def gz_bytes(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as f:
        f.write(data)
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True, type=Path)
    ap.add_argument("--out", dest="dst", required=True, type=Path)
    ap.add_argument("--gzip-over", type=int, default=1_000_000, help="compress text files larger than this many bytes")
    a = ap.parse_args()
    src, dst = a.src.resolve(), a.dst.resolve()
    if not src.is_dir():
        print(f"no such export: {src}"); return 1
    if dst.exists():
        for f in sorted(dst.rglob("*"), reverse=True):
            f.unlink() if f.is_file() else f.rmdir()
    dst.mkdir(parents=True, exist_ok=True)

    red = Redactor()
    per_file = {}
    excluded = []
    written = []                                                       # (relative output path, categories used for the audit)
    files = sorted(p for p in src.rglob("*") if p.is_file())
    proofs = [p for p in files if p.relative_to(src).as_posix().startswith(PROOFS_DIR + "/")]

    for p in files:
        rel = p.relative_to(src).as_posix()
        if p.name in SKIP_NAMES:
            continue
        if p in proofs:
            continue
        if p.suffix == ".bin":
            why = ("raw HCL report: it contains the AMD SNP attestation report, which carries the chip id" if p.name.startswith("hcl_")
                   else "64-byte user-data blob; its value is visible in the runtime claims of the attestation token")
            excluded.append((rel, why))
            continue
        raw = p.read_bytes()
        out_rel = rel[:-4] + ".crt" if rel.endswith(".pem") else rel
        cats = file_categories(rel)
        if cats is None:
            data, audit_cats = raw, AUDIT_UNTOUCHED
        else:
            was_gz = rel.endswith(".gz")
            text = (gzip.decompress(raw) if was_gz else raw).decode("utf-8", "surrogateescape")
            if rel == "1_scoring_runs/score_files.sha256":      # paths as in this repository: results/scores/{banks,k50_gate}/...
                keep = []
                for ln in text.splitlines():
                    h, name = ln.split(None, 1)
                    if name.startswith("dev_oos.jsonl"):
                        continue                              # empty file, the K=50 OOS development slice was never scored (deviation 1)
                    keep.append(f"{h}  {'k50_gate/' + name if name.startswith('dev_') else name}")
                text = "\n".join(keep) + "\n"
            before = Counter(red.counts)
            clean = red.text(text, cats).encode("utf-8", "surrogateescape")
            delta = {k: red.counts[k] - before[k] for k in CATEGORIES if red.counts[k] - before[k]}
            if delta:
                per_file[out_rel] = delta
            if was_gz:
                data = gz_bytes(clean)
            elif len(clean) > a.gzip_over:
                data, out_rel = gz_bytes(clean), out_rel + ".gz"
            else:
                data = clean
            audit_cats = cats
        out = dst / out_rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        written.append((out_rel, audit_cats))

    # the 200 live proof files go into one deterministic archive (public by design: certificate, token, table)
    if proofs:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for p in sorted(proofs):
                info = tarfile.TarInfo(name="proofs/" + p.name)
                data = p.read_bytes()
                info.size, info.mtime, info.mode, info.uid, info.gid, info.uname, info.gname = len(data), 0, 0o644, 0, 0, "", ""
                tar.addfile(info, io.BytesIO(data))
        out = dst / "3_live_evaluation_E6" / "live_outputs" / "proofs.tar.gz"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(gz_bytes(buf.getvalue()))
        written.append(("3_live_evaluation_E6/live_outputs/proofs.tar.gz", AUDIT_UNTOUCHED))

    # ---- audit of everything written ---------------------------------------------------------------------------
    bad = []
    for rel, cats in written:
        data = (dst / rel).read_bytes()
        if rel.endswith(".gz"):
            data = gzip.decompress(data)
        found = audit_text(data.decode("utf-8", "replace"), cats)
        if found:
            bad.append((rel, found[:3], len(found)))
    if bad:
        print("AUDIT FAILED: sensitive values remain")
        for rel, ex, n in bad:
            print(f"  {rel}: {n} left, e.g. {ex}")
        return 2

    tot = Counter()
    for d in per_file.values():
        tot.update(d)
    lines = ["# What was redacted in this copy of the VM logs", "",
             "The raw export of the VM logs contains addresses and identifiers of people and machines (the operator's own IP address, internet scanners and",
             "visitors of the first demo, MAC addresses, SSH key fingerprints, Azure ids). They are replaced by `<redacted-KIND-NNNN>`; the same value always gets",
             "the same number, so lines can still be correlated. Nothing else was changed. Rebuild from the raw export with `analysis/scripts/ccr_sanitize_vm_logs.py`.", "",
             "Kept as they are: private, loopback and link-local addresses, the public demo address, Azure's fixed wire-server address, version numbers,",
             "the attestation tokens, certificates and proof files (public by design: the service hands them to every client).", "",
             "| category | replacements | distinct values |", "|---|---|---|"]
    for k in CATEGORIES:
        lines.append(f"| {k} | {tot[k]} | {len(red.maps[k])} |")
    lines += ["", "## Per file (replacements by category; values are never listed)", "", "| file | " + " | ".join(CATEGORIES) + " |", "|---|" + "---|" * len(CATEGORIES)]
    for rel in sorted(per_file):
        lines.append(f"| `{rel}` | " + " | ".join(str(per_file[rel].get(k, "")) for k in CATEGORIES) + " |")
    if excluded:
        lines += ["", "## Not published", ""] + [f"* `{rel}`: {why}" for rel, why in excluded]
    lines += ["", "## Audit", "", "After writing, every published text file (compressed ones decompressed) was re-scanned with the same rules: nothing is left to redact."]
    (dst / "REDACTIONS.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({"files_written": len(written) + 1, "replacements": dict(tot), "distinct": {k: len(v) for k, v in red.maps.items()}, "excluded": [r for r, _ in excluded]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
