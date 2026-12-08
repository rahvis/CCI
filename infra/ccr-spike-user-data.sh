#!/usr/bin/env bash
# Reproduces the hardware-binding spike on an Azure DCasv5 confidential VM (run as root).
# Claim under test: bytes written to the vTPM user-data NV index 0x1400002 appear in the HCL runtime data
# whose SHA-256 is the SEV-SNP REPORT_DATA, and in the MAA token's x-ms-isolation-tee claims.
set -euo pipefail
command -v tpm2_nvwrite >/dev/null || apt-get install -y tpm2-tools
tpm2_nvreadpublic 0x1400002 >/dev/null 2>&1 || tpm2_nvdefine 0x1400002 -C o -s 64 -a "ownerread|ownerwrite|authread|authwrite|no_da"
python3 - <<'PY'
import hashlib
open("/tmp/ud.bin", "wb").write(hashlib.sha256(b"ccr-spike").digest() + bytes(32))
PY
tpm2_nvwrite 0x1400002 -C o -i /tmp/ud.bin
tpm2_nvread 0x1400001 -C o -s 2900 > /tmp/hcl.bin
python3 - <<'PY'
import hashlib, json, struct
b = open("/tmp/hcl.bin", "rb").read()
report_data = b[0x20 + 0x50: 0x20 + 0x90]
off = 0x20 + 0x4A0
size = struct.unpack("<5I", b[off:off + 20])[4]
rt = b[off + 20: off + 20 + size].rstrip(b"\0")
j = json.loads(rt)
print("user-data in runtime JSON :", j["user-data"][:64].lower())
print("sha256(runtime JSON)      :", hashlib.sha256(rt).hexdigest())
print("REPORT_DATA (first 32 B)  :", report_data[:32].hex())
assert hashlib.sha256(rt).digest() == report_data[:32]
assert j["user-data"].lower() == open("/tmp/ud.bin", "rb").read().hex()
print("OK: the SEV-SNP REPORT_DATA commits to the user-data")
PY
echo "now: AttestationClient -a https://sharedeus2.eus2.attest.azure.net -n x -o token  (claims x-ms-isolation-tee: x-ms-runtime.user-data, x-ms-sevsnpvm-reportdata)"
