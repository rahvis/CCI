#!/usr/bin/env bash
# Mac side: copy an audited run from the confidential VM to this machine, plus a PRIVATE raw dump of the VM's system logs for the run window.
#
#   ccr_export_audit_run.sh RUN_ID [DEST]       (default DEST: ~/Desktop/CCR_AUDIT_RUN_<RUN_ID>)
#
# DEST/bundle/      the run directory as the driver wrote it (already sanitised at source; this is what goes to GitHub after the checks)
# DEST/raw_vm_logs/ PRIVATE: journals of the run window, auth/sudo/ssh logs with real addresses, dpkg and kernel logs. Never published.
# Both parts are verified against checksums after the copy.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="${1:?usage: ccr_export_audit_run.sh RUN_ID [DEST]}"
DEST="${2:-$HOME/Desktop/CCR_AUDIT_RUN_$RUN}"
VM="bash $HERE/vm.sh"
mkdir -p "$DEST"

echo "[export] building the raw log dump on the VM"
$VM ssh "set -e; R=\$HOME/ccr/audit_runs/$RUN; test -f \$R/FINAL.json || { echo 'run is not closed (no FINAL.json)'; exit 3; }
SINCE=\$(python3 - <<'PY'
import gzip, json, glob, os
f = sorted(glob.glob(os.path.expanduser('~/ccr/audit_runs/$RUN/chain/events-0000-*')))[0]
d = gzip.decompress(open(f,'rb').read()) if f.endswith('.gz') else open(f,'rb').read()
t = json.loads(d.split(b'\n')[0])['t']          # 2026-12-10T05:31:22.123456Z
print(t[:19].replace('T',' '))
PY
)
D=\$HOME/ccr/audit_runs/${RUN}_raw_vm_logs; rm -rf \$D; mkdir -p \$D
for u in vllm cci-webapp cci-tls-proxy ssh; do sudo journalctl -u \$u --since \"\$SINCE\" --no-pager -o short-iso > \$D/journal_\$u.log 2>/dev/null || true; done
sudo journalctl _COMM=sudo --since \"\$SINCE\" --no-pager -o short-iso > \$D/journal_sudo.log 2>/dev/null || true
sudo journalctl -k --since \"\$SINCE\" --no-pager -o short-iso > \$D/journal_kernel.log 2>/dev/null || true
sudo dmesg > \$D/dmesg.txt 2>/dev/null || true
sudo sh -c 'cp /var/log/auth.log /var/log/auth.log.1 /var/log/syslog /var/log/syslog.1 /var/log/dpkg.log /var/log/dpkg.log.1 '\$D'/ 2>/dev/null' || true
sudo chown -R \$(id -un):\$(id -gn) \$D
sudo journalctl --list-boots --no-pager > \$D/boots.txt 2>/dev/null || true
(cd \$D && sha256sum * > SHA256SUMS)
tar czf \$HOME/ccr/audit_runs/${RUN}_raw_vm_logs.tgz -C \$HOME/ccr/audit_runs ${RUN}_raw_vm_logs
echo built \$(du -sh \$HOME/ccr/audit_runs/${RUN}_raw_vm_logs.tgz | cut -f1)"

echo "[export] copying the bundle"
rm -rf "$DEST/bundle"
$VM ssh "cd \$HOME/ccr/audit_runs && tar czf - $RUN" | tar xzf - -C "$DEST" 2>/dev/null
mv "$DEST/$RUN" "$DEST/bundle"
echo "[export] copying the raw log dump"
rm -rf "$DEST/raw_vm_logs"; mkdir -p "$DEST/raw_vm_logs"
$VM ssh "cat \$HOME/ccr/audit_runs/${RUN}_raw_vm_logs.tgz" | tar xzf - -C "$DEST/raw_vm_logs" --strip-components=1 2>/dev/null

echo "[export] checking checksums"
( cd "$DEST/bundle" && shasum -a 256 -c SHA256SUMS --quiet ) && echo "  bundle: every file matches SHA256SUMS"
( cd "$DEST/raw_vm_logs" && shasum -a 256 -c SHA256SUMS --quiet ) && echo "  raw logs: every file matches SHA256SUMS"
echo "[export] done: $DEST"
