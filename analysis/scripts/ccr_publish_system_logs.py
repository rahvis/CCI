#!/usr/bin/env python3
"""Publishable copy of raw VM logs (system logs, journals, deployment output): the redaction rules of ccr_sanitize_vm_logs.py, plus the removal of
strings that the operator wants to keep out of a public repository.

    ccr_publish_system_logs.py --in RAW_DIR --out OUT_DIR [--private FILE] [--skip NAME ...] [--gzip-over BYTES]

RAW_DIR   a directory of raw log files as copied from the VM. If it holds the SHA256SUMS that was written on the VM at collection time, the raw files
          are checked against it first.
--private FILE  strings that must not appear in any published file, one per line as ``kind: value`` (kind = domain | name | secret; ``#`` starts a
          comment). The file belongs to the operator and stays private: this script never prints or stores the values. A domain (with any
          sub-domain in front of it) becomes ``<redacted-domain>``, a name ``<redacted-name>``, a secret ``<redacted-secret>``.

Writes the cleaned files (files above --gzip-over bytes are gzip-compressed without a time stamp), SHA256SUMS (published files), RAW_SHA256SUMS (the raw
files, so that whoever holds them can check that they are what was cleaned), and REDACTIONS.md (counts only, never values). Deterministic: pseudonyms
are numbered in order of appearance over the sorted file list. Afterwards every published file (compressed ones decompressed) is scanned again; an
address, identifier or private string that is still there is an error, and OUT_DIR is removed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr.sanitize import CATEGORIES, Redactor, audit_text, file_categories  # noqa: E402

KINDS = ("domain", "name", "secret")
RAW_LIST = "SHA256SUMS"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gz_bytes(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as f:
        f.write(data)
    return buf.getvalue()


def load_private(path: Path):
    rules = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        kind, sep, value = line.partition(":")
        kind, value = kind.strip().lower(), value.strip()
        if not sep or kind not in KINDS or not value:
            raise SystemExit(f"{path.name}:{n}: expected 'kind: value' with kind one of {', '.join(KINDS)}")
        body = re.escape(value).replace(r"\ ", r"[\s_-]+")
        rules.append((kind, re.compile((r"(?:[a-z0-9-]+\.)*" + body) if kind == "domain" else body, re.I)))
    return rules


def categories_for(rel: str):
    """The redaction categories of a log file: those of its place in the first export, and e-mail addresses everywhere (scanners try them as user
    names; kernel banners carry developers' addresses)."""
    name = rel[:-3] if rel.endswith(".gz") else rel
    if name.startswith("auth.log"):
        pseudo = "6_system_logs/" + name
    elif name in ("journal_sudo.log", "journal_ssh.log"):
        pseudo = "5_sudo_and_ssh_trail/" + name
    else:
        pseudo = "6_system_logs/" + name
    cats = set(file_categories(pseudo) or ()) | {"email"}
    return tuple(c for c in CATEGORIES if c in cats)


def check_raw_list(src: Path, files):
    """The raw export carries the SHA256SUMS written on the VM: every file must still match it. Returns the list of problems."""
    listing = src / RAW_LIST
    if not listing.is_file():
        return []
    want = {}
    for line in listing.read_text().splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            want[parts[1].lstrip("*").removeprefix("./")] = parts[0]
    bad = []
    for p in files:
        rel = p.relative_to(src).as_posix()
        if rel in want and sha256(p.read_bytes()) != want[rel]:
            bad.append(f"{rel} differs from the SHA256SUMS written on the VM")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--in", dest="src", required=True, type=Path)
    ap.add_argument("--out", dest="dst", required=True, type=Path)
    ap.add_argument("--private", type=Path)
    ap.add_argument("--skip", nargs="*", default=[], help="file names (inside RAW_DIR) that are not published")
    ap.add_argument("--gzip-over", type=int, default=1_000_000)
    a = ap.parse_args()
    src, dst = a.src.resolve(), a.dst.resolve()
    if not src.is_dir():
        print(f"no such directory: {src}")
        return 1
    rules = load_private(a.private) if a.private else []
    files = sorted(p for p in src.rglob("*") if p.is_file() and p.name != RAW_LIST and p.relative_to(src).as_posix() not in set(a.skip))
    problems = check_raw_list(src, files)
    if problems:
        print("RAW FILES DO NOT MATCH THEIR LIST:\n  " + "\n  ".join(problems))
        return 3
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)

    red = Redactor()
    per_file, private_per_file, written, raw_sums = {}, Counter(), [], []
    for p in files:
        rel = p.relative_to(src).as_posix()
        raw = p.read_bytes()
        raw_sums.append(f"{sha256(raw)}  {rel}")
        text = (gzip.decompress(raw) if rel.endswith(".gz") else raw).decode("utf-8", "surrogateescape")
        for kind, rx in rules:
            text, n = rx.subn(f"<redacted-{kind}>", text)
            if n:
                private_per_file[(rel, kind)] += n
        cats = categories_for(rel)
        before = Counter(red.counts)
        clean = red.text(text, cats).encode("utf-8", "surrogateescape")
        delta = {k: red.counts[k] - before[k] for k in CATEGORIES if red.counts[k] - before[k]}
        if delta:
            per_file[rel] = delta
        stem = rel[:-3] if rel.endswith(".gz") else rel
        data, out_rel = (gz_bytes(clean), stem + ".gz") if rel.endswith(".gz") or len(clean) > a.gzip_over else (clean, stem)
        out = dst / out_rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        written.append((out_rel, cats))

    bad = []
    for out_rel, cats in written:
        data = (dst / out_rel).read_bytes()
        txt = (gzip.decompress(data) if out_rel.endswith(".gz") else data).decode("utf-8", "replace")
        left = audit_text(txt, cats)
        if left:
            bad.append(f"{out_rel}: {len(left)} address or identifier values left, e.g. kind {left[0][0]}")
        bad += [f"{out_rel}: a private {kind} string is left" for kind, rx in rules if rx.search(txt)]
    if bad:
        shutil.rmtree(dst)
        print("AUDIT FAILED (nothing written):\n  " + "\n  ".join(bad))
        return 2

    (dst / "SHA256SUMS").write_text("".join(f"{sha256((dst / r).read_bytes())}  {r}\n" for r, _ in sorted(written)))
    (dst / "RAW_SHA256SUMS").write_text("\n".join(sorted(raw_sums, key=lambda s: s.split(None, 1)[1])) + "\n")
    tot = Counter()
    for d in per_file.values():
        tot.update(d)
    private_tot = Counter()
    for (rel, kind), n in private_per_file.items():
        private_tot[kind] += n
    lines = ["# What was redacted in this copy of the logs", "",
             "Addresses and identifiers of people and machines (internet scanners and visitors, the operator's address, MAC addresses, SSH key fingerprints, Azure ids,",
             "e-mail addresses) are replaced by `<redacted-KIND-NNNN>`; the same value always gets the same number, so lines can still be correlated.",
             "Strings that the operator keeps out of public repositories (a host name, personal names, a credential hash) are replaced by `<redacted-domain>`,",
             "`<redacted-name>` and `<redacted-secret>`. Nothing else was changed. Only counts are listed here, never values.", "",
             "| category | replacements | distinct values |", "|---|---|---|"]
    lines += [f"| {k} | {tot[k]} | {len(red.maps[k])} |" for k in CATEGORIES]
    lines += [f"| private {k} | {private_tot[k]} | |" for k in KINDS if rules and any(r[0] == k for r in rules)]
    lines += ["", "## Per file (replacements; values are never listed)", "", "| file | " + " | ".join(CATEGORIES) + " | " + " | ".join(f"private {k}" for k in KINDS) + " |",
              "|---|" + "---|" * (len(CATEGORIES) + len(KINDS))]
    for rel in sorted(set(per_file) | {r for r, _ in private_per_file}):
        d = per_file.get(rel, {})
        lines.append(f"| `{rel}` | " + " | ".join(str(d.get(k, "")) for k in CATEGORIES) + " | " + " | ".join(str(private_per_file.get((rel, k), "")) for k in KINDS) + " |")
    lines += ["", "## Audit", "", "After writing, every published file (compressed ones decompressed) was scanned again with the same rules: nothing is left to redact, and none of the private strings occurs."]
    (dst / "REDACTIONS.md").write_text("\n".join(lines) + "\n")
    print(f"published {len(written)} files into {dst}; replacements {dict(tot)}; private strings removed {dict(private_tot)}; audit clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
