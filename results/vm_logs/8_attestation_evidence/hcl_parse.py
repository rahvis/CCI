import sys, json, hashlib, struct
b = open(sys.argv[1], 'rb').read()
print("len", len(b), "hdr", b[:8], b[:0x20].hex())
snp = b[0x20:0x20+0x4A0]
report_data = snp[0x50:0x90]
print("REPORT_DATA", report_data.hex())
# runtime data header at 0x4C0
off = 0x20 + 0x4A0
hdr = struct.unpack("<5I", b[off:off+20])
print("runtime hdr (data_size, version, report_type, hash_type, var_size):", hdr)
var = b[off+20: off+20+hdr[4]]
try:
    j = json.loads(var.rstrip(b"\x00"))
    print("runtime keys:", list(j.keys()))
    print("user-data:", j.get("user-data"))
except Exception as e:
    print("json parse failed", e, var[:80])
    j = None
h = hashlib.sha256(var.rstrip(b"\x00")).digest()
print("sha256(runtime json) == REPORT_DATA[:32]:", h == report_data[:32], " rest zero:", set(report_data[32:]) == {0})
print("sha256 (full var):", hashlib.sha256(var).hexdigest()[:16], " first32 of RD:", report_data[:32].hex()[:16])
