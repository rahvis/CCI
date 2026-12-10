"""Tamper-evident execution log: an append-only SHA-256 hash chain of JSON records, written by ONE process.

Standard library only (Python >= 3.10): this file runs on the confidential VM next to the scorer. The independent checker
``tools/audit/verify_run.py`` re-implements the verification on purpose (it must not trust this module).

A record is  {"seq": n, "t": "<UTC, microseconds>Z", "mono_ns": <monotonic clock>, "type": "...", "d": {...}, "prev": "<hash of record n-1>"}
and is stored as one line: the canonical JSON of the record plus its own ``"hash"`` = SHA-256 of the canonical JSON of the record without it.
Canonical JSON = sorted keys, no spaces, UTF-8, no NaN/Infinity. The first record has ``prev`` = 64 zeros.

The chain is split into segments (``events-NNNN-<name>.jsonl``, gzip-compressed once closed). A segment continues the chain of the previous
one, so editing, deleting, inserting, reordering or truncating any record (or a whole segment) breaks a hash or a link. Anchors
(``anchor.py``) tie the head hash to Microsoft-signed attestation tokens, which also gives the log a trusted clock.

Crash safety: records are flushed and fsynced one by one; a closed segment is compressed into a temporary file and renamed, so a crash leaves either the
raw segment, or both files with identical content, never a half-written compressed file in the place of the segment. ``_resume`` repairs these states
and verifies the whole chain before it appends anything.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Tuple

SCHEMA = "ccr-audit/1"
GENESIS = "0" * 64
_SEGMENT = re.compile(r"^events-(\d{4})-([A-Za-z0-9_.-]+)\.jsonl(\.gz)?$")
SCRUB_FIELDS = ("error", "stdout_tail", "argv", "output", "status_lines")      # free text from outside: passed through the scrubber before it is hashed


class ChainError(Exception):
    """The log is not a valid chain (edited, truncated, reordered or mixed with another run)."""


def canon(o) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_hex(b) -> str:
    return hashlib.sha256(b.encode("utf-8") if isinstance(b, str) else b).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def record_hash(rec: dict) -> str:
    """Hash of a record without its own ``hash`` field."""
    return sha256_hex(canon({k: v for k, v in rec.items() if k != "hash"}))


def _gz_ok(path: Path) -> Optional[bytes]:
    """The decompressed bytes of a gzip file, or None if it is empty, truncated or corrupt (an empty file is NOT an empty segment)."""
    try:
        raw = path.read_bytes()
        return gzip.decompress(raw) if raw else None
    except (OSError, EOFError, gzip.BadGzipFile):
        return None


def segment_files(directory, repair: bool = False) -> List[Path]:
    """The segments of a log directory in chain order.

    When a raw segment and a compressed twin of the same index both exist (a crash between compressing and deleting), the twin counts only if it
    decompresses to exactly the raw bytes; an unreadable twin is ignored (and deleted when ``repair``), a readable twin that differs is an error."""
    by_idx: Dict[int, Dict[str, Path]] = {}
    for p in Path(directory).iterdir():
        m = _SEGMENT.match(p.name)
        if m:
            by_idx.setdefault(int(m.group(1)), {})["gz" if p.name.endswith(".gz") else "raw"] = p
    out: List[Path] = []
    for i in sorted(by_idx):
        files = by_idx[i]
        if len(files) == 1:
            out.append(next(iter(files.values())))
            continue
        raw, gz = files["raw"], files["gz"]
        data = _gz_ok(gz)
        if data is None:                                   # half-written twin: the raw segment is the truth
            if repair:
                gz.unlink()
            out.append(raw)
        elif data == raw.read_bytes():                     # complete twin: the raw copy is redundant
            if repair:
                raw.unlink()
            out.append(gz)
        else:
            raise ChainError(f"segment {i:04d}: the raw file and its compressed twin differ")
    return out


def read_lines(path: Path) -> List[bytes]:
    if path.name.endswith(".gz"):
        data = _gz_ok(path)
        if data is None:
            raise ChainError(f"{path.name}: the compressed segment is empty, truncated or corrupt")
    else:
        data = path.read_bytes()
    return data.split(b"\n")


def iter_records(directory, verify: bool = True) -> Iterator[dict]:
    """Yield every record of the chain in order; with ``verify`` raise ChainError at the first broken link or hash."""
    prev, seq = GENESIS, -1
    for path in segment_files(directory):
        lines = read_lines(path)
        for k, raw in enumerate(lines):
            if not raw:
                if k != len(lines) - 1:
                    raise ChainError(f"{path.name}: empty line {k}")
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError as e:
                raise ChainError(f"{path.name}: line {k + 1} is not JSON ({e})") from e
            if verify:
                if rec.get("seq") != seq + 1:
                    raise ChainError(f"{path.name}: line {k + 1}: seq {rec.get('seq')} after {seq}")
                if rec.get("prev") != prev:
                    raise ChainError(f"{path.name}: line {k + 1} (seq {rec.get('seq')}): prev does not match the previous record")
                if rec.get("hash") != record_hash(rec):
                    raise ChainError(f"{path.name}: line {k + 1} (seq {rec.get('seq')}): hash does not match the content")
            prev, seq = rec["hash"], rec["seq"]
            yield rec


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def gzip_file(src: Path, dst: Path) -> None:
    """Deterministic gzip (no name, no time stamp) written to a temporary file, checked by decompressing, then renamed into place."""
    data = src.read_bytes()
    tmp = dst.with_name(dst.name + ".tmp")
    with open(tmp, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
        gz.write(data)
        gz.flush()
    with open(tmp, "rb+") as fh:
        fh.flush()
        os.fsync(fh.fileno())
    if _gz_ok(tmp) != data:
        tmp.unlink()
        raise ChainError(f"compressing {src.name} failed its read-back check")
    os.replace(tmp, dst)
    _fsync_dir(dst.parent)


def _scrub_value(v, fn: Callable[[str], str]):
    if isinstance(v, str):
        return fn(v)
    if isinstance(v, list):
        return [_scrub_value(x, fn) for x in v]
    return v


class AuditLog:
    """Append-only hash chain in ``directory``; thread-safe; resumes (and fully re-verifies) an existing log.

    ``scrub`` (optional) is applied to the free-text fields in ``SCRUB_FIELDS`` (error messages, command lines, output tails) before they are hashed;
    prompts, tokens and numbers are never touched."""

    def __init__(self, directory, run_id: str, scrub: Optional[Callable[[str], str]] = None):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.scrub = scrub
        self._lock = threading.RLock()
        self.seq = -1
        self.head = GENESIS
        self.counts: Dict[str, int] = {}
        self._fh = None
        self._cur: Optional[Path] = None
        self.segment_name: Optional[str] = None
        self.trimmed_bytes = 0
        self._resume()

    # ---- resume ---------------------------------------------------------------------------------------------------------
    def _resume(self) -> None:
        for p in self.dir.glob("*.tmp"):                       # a compression that never finished
            p.unlink()
        segs = segment_files(self.dir, repair=True)
        if not segs:
            return
        last = segs[-1]
        if not last.name.endswith(".gz"):                      # active segment of a crashed run: cut a torn last line
            data = last.read_bytes()
            if data and not data.endswith(b"\n"):
                cut = data.rfind(b"\n") + 1
                self.trimmed_bytes = len(data) - cut
                with open(last, "rb+") as fh:
                    fh.truncate(cut)
        for rec in iter_records(self.dir, verify=True):       # raises ChainError on any damage: never append to a broken chain
            self.seq, self.head = rec["seq"], rec["hash"]
            self.counts[rec["type"]] = self.counts.get(rec["type"], 0) + 1
        if not last.name.endswith(".gz"):                      # continue in the same raw segment
            self.segment_name = _SEGMENT.match(last.name).group(2)
            self._cur = last
            self._fh = open(last, "ab")

    def _next_index(self) -> int:
        idx = [int(_SEGMENT.match(p.name).group(1)) for p in self.dir.iterdir() if _SEGMENT.match(p.name)]
        return max(idx) + 1 if idx else 0

    # ---- segments -------------------------------------------------------------------------------------------------------
    def segment(self, name: str) -> Path:
        """Close the current segment (compress it) and open the next one; the chain continues. Numbers stay contiguous."""
        with self._lock:
            self._close_segment()
            self.segment_name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
            path = self.dir / f"events-{self._next_index():04d}-{self.segment_name}.jsonl"
            self._fh = open(path, "ab")
            self._cur = path
            _fsync_dir(self.dir)
            return path

    def _close_segment(self) -> None:
        if self._fh is None:
            return
        self._fh.flush()
        os.fsync(self._fh.fileno())
        self._fh.close()
        self._fh = None
        raw, self._cur = self._cur, None
        if raw is not None and raw.exists():
            if raw.stat().st_size > 0:
                gzip_file(raw, raw.with_name(raw.name + ".gz"))
            raw.unlink()                                        # an empty segment disappears (its number is reused)
        _fsync_dir(self.dir)

    def close(self) -> None:
        with self._lock:
            self._close_segment()

    # ---- events ---------------------------------------------------------------------------------------------------------
    def event(self, typ: str, **d) -> dict:
        """Append one record and return it (with its hash). The payload must be plain JSON data."""
        with self._lock:
            if self._fh is None:
                raise RuntimeError("audit log: no open segment (call segment() first)")
            if self.scrub is not None:
                for k in SCRUB_FIELDS:
                    if k in d:
                        d[k] = _scrub_value(d[k], self.scrub)
            rec = {"seq": self.seq + 1, "t": utc_now(), "mono_ns": time.monotonic_ns(), "type": typ, "d": d, "prev": self.head}
            h = record_hash(rec)
            rec["hash"] = h
            line = (canon(rec) + "\n").encode("utf-8")
            self._fh.write(line)
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self.seq, self.head = rec["seq"], h
            self.counts[typ] = self.counts.get(typ, 0) + 1
            return rec

    def snapshot(self) -> Tuple[int, str]:
        with self._lock:
            return self.seq, self.head


def verify_dir(directory) -> dict:
    """Quick self-check used by the driver and the tests (the independent verifier is tools/audit/verify_run.py)."""
    n, head, kinds = 0, GENESIS, {}
    try:
        for rec in iter_records(directory, verify=True):
            n, head = n + 1, rec["hash"]
            kinds[rec["type"]] = kinds.get(rec["type"], 0) + 1
    except ChainError as e:
        return {"ok": False, "error": str(e), "records": n}
    return {"ok": True, "records": n, "head": head, "types": kinds}
