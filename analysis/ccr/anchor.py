"""Hardware anchors for the audit log: Microsoft Azure Attestation (MAA) tokens that commit to a chain hash.

Standard library only; runs on the Azure confidential VM. ``AttestationClient`` (Azure guest attestation, root only) reads the vTPM quote and
the SEV-SNP report of the VM and asks MAA for a token. The *nonce* we pass is hashed into the TPM quote and returned in the signed token
(claim ``x-ms-runtime.client-payload.nonce``), so a token proves: "at time ``iat`` this SEV-SNP VM, in this state, was asked to attest this nonce".
With nonce = hash of an ``anchor_request`` record the token pins the whole chain up to that record, and (because the next record carries the hash
of the token) every later record to a time after ``iat``.

This uses the nonce path, not the vTPM user-data index 0x1400002: that index belongs to the live service, which rewrites it when it refreshes its own
evidence; a second writer could make the service's token carry the wrong user-data.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import urllib.request
from typing import Dict, Tuple

DEFAULT_MAA = "https://sharedeus2.eus2.attest.azure.net"
DEFAULT_BIN = "/usr/local/bin/AttestationClient"


class AnchorError(RuntimeError):
    pass


def request_token(nonce: str, maa: str = DEFAULT_MAA, binary: str = DEFAULT_BIN, sudo=None, timeout: float = 120.0) -> str:
    cmd = [binary, "-a", maa, "-n", nonce, "-o", "token"]
    if sudo is None:
        sudo = os.geteuid() != 0
    if sudo:
        cmd = ["sudo", "-n"] + cmd
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AnchorError(f"attestation client failed to run: {e}") from e
    jwt = r.stdout.strip()
    if r.returncode != 0 or jwt.count(".") != 2:
        raise AnchorError(f"attestation client exited {r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
    return jwt


def _b64url_json(part: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def decode(jwt: str) -> Tuple[dict, dict]:
    """Header and claims of a JWT, NOT verified (verification is the auditor's job: signature against the issuer's keys)."""
    h, p, _ = jwt.split(".")
    return _b64url_json(h), _b64url_json(p)


def claims_summary(jwt: str) -> Dict:
    """What goes into the chain record: only fields that identify neither person nor chip (the full token is stored next to the log)."""
    head, c = decode(jwt)
    tee = c.get("x-ms-isolation-tee", {}) or {}
    rt = c.get("x-ms-runtime", {}) or {}
    nonce_b64 = (rt.get("client-payload") or {}).get("nonce", "")
    try:
        nonce = base64.b64decode(nonce_b64 + "=" * (-len(nonce_b64) % 4)).decode("utf-8")
    except Exception:
        nonce = ""
    vmid = str(c.get("x-ms-azurevm-vmid", ""))
    return {
        "kid": head.get("kid"), "alg": head.get("alg"),
        "iss": c.get("iss"), "iat": c.get("iat"), "exp": c.get("exp"), "nbf": c.get("nbf"),
        "nonce": nonce,
        "attestation_type": tee.get("x-ms-attestation-type"), "compliance": tee.get("x-ms-compliance-status"),
        "debuggable": tee.get("x-ms-sevsnpvm-is-debuggable"), "launch_measurement": tee.get("x-ms-sevsnpvm-launchmeasurement"),
        "vmpl": tee.get("x-ms-sevsnpvm-vmpl"), "microcode_svn": tee.get("x-ms-sevsnpvm-microcode-svn"), "snpfw_svn": tee.get("x-ms-sevsnpvm-snpfw-svn"),
        "bootloader_svn": tee.get("x-ms-sevsnpvm-bootloader-svn"), "guest_svn": tee.get("x-ms-sevsnpvm-guestsvn"),
        "secure_boot": c.get("secureboot"), "kernel_debug": c.get("x-ms-azurevm-kerneldebug-enabled"), "boot_debug": c.get("x-ms-azurevm-bootdebug-enabled"),
        "os": f"{c.get('x-ms-azurevm-osdistro')} {c.get('x-ms-azurevm-osversion-major')}.{c.get('x-ms-azurevm-osversion-minor')}",
        "vm_fingerprint": hashlib.sha256(vmid.encode()).hexdigest()[:16] if vmid else None,     # same VM across anchors, without publishing its id here
    }


def fetch_jwks(maa: str = DEFAULT_MAA, timeout: float = 60.0) -> bytes:
    """The issuer's public signing keys (what an auditor needs to verify the tokens offline)."""
    with urllib.request.urlopen(maa.rstrip("/") + "/certs", timeout=timeout) as r:
        return r.read()
