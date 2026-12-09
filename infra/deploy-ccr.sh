#!/usr/bin/env bash
# Deploys the CCR service on the Azure confidential VM FROM THE PUBLIC REPOSITORY (no files are copied
# from a developer machine), builds it on the VM, and starts it. Usage:
#     sudo infra/deploy-ccr.sh [git-ref]        (default: main)
# The deployed code identity is the git tree hash of src/webapp at the checked-out commit; it is part
# of the attested configuration (see lib/ccr/core.ts: Config.code.git_tree). Rollback: the previous
# runtime directory is kept as /opt/cci/webapp.prev.<timestamp>.
set -euo pipefail
REF="${1:-main}"
REPO_URL="${CCR_REPO_URL:-https://github.com/rahvis/CCI.git}"
ROOT=/opt/cci
REPO="$ROOT/repo"
TS=$(date +%s)

command -v tpm2_nvwrite >/dev/null || apt-get install -y tpm2-tools
if [ -d "$REPO/.git" ]; then git -C "$REPO" fetch --tags origin; else git clone "$REPO_URL" "$REPO"; fi
git -C "$REPO" checkout --force "$REF"
git -C "$REPO" reset --hard "$(git -C "$REPO" rev-parse --verify -q "origin/$REF" || git -C "$REPO" rev-parse HEAD)"
COMMIT=$(git -C "$REPO" rev-parse HEAD)
TREE=$(git -C "$REPO" rev-parse HEAD:src/webapp)
echo "[deploy] commit $COMMIT  src/webapp tree $TREE"

bash "$REPO/infra/ccr-model-manifest.sh" >/dev/null
VLLM_VERSION=$("$ROOT/venv/bin/pip" show vllm 2>/dev/null | awk '/^Version:/ {print $2}')

# The VM is memory constrained (vLLM holds ~10 GB): free it while the Next.js build runs.
systemctl stop cci-webapp || true
systemctl stop vllm || true
cd "$REPO/src/webapp"
npm ci --no-audit --no-fund
NODE_OPTIONS=--max-old-space-size=3072 npm run build
npm test
rm -rf "$ROOT/webapp-new" && mkdir -p "$ROOT/webapp-new"
cp -a .next/standalone/. "$ROOT/webapp-new/"
mkdir -p "$ROOT/webapp-new/.next" && cp -a .next/static "$ROOT/webapp-new/.next/static"
mkdir -p public && cp -a public "$ROOT/webapp-new/public" && cp -a calibration "$ROOT/webapp-new/calibration"
[ -d "$ROOT/webapp" ] && mv "$ROOT/webapp" "$ROOT/webapp.prev.$TS"
mv "$ROOT/webapp-new" "$ROOT/webapp"

mkdir -p /etc/systemd/system/cci-webapp.service.d
cat > /etc/systemd/system/cci-webapp.service.d/ccr.conf <<CONF
[Service]
Environment=CCR_CODE_TREE=$TREE
Environment=CCR_VLLM_VERSION=$VLLM_VERSION
Environment=CCR_MODEL_MANIFEST=$ROOT/model/ccr-model.json
Environment=CCR_DTYPE=float32
Environment=NODE_ENV=production
CONF
systemctl daemon-reload
systemctl start vllm
for i in $(seq 1 90); do curl -sf http://127.0.0.1:8000/v1/models >/dev/null && break; sleep 5; done
START=$(date +%s)
systemctl restart cci-webapp
# the TLS-terminating reverse proxy is part of the repository as well
mkdir -p "$ROOT/tls-proxy" && install -m 0644 "$REPO/src/tls-proxy/server.js" "$ROOT/tls-proxy/server.js"
systemctl restart cci-tls-proxy || true

echo "[deploy] waiting for the in-enclave calibration ceremony (about 13 minutes on this CPU)..."
for i in $(seq 1 480); do
  S=$(curl -s http://127.0.0.1:3000/api/attestation || true)
  PHASE=$(printf '%s' "$S" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("phase",""))' 2>/dev/null || true)
  [ "$PHASE" = ready ] && break
  [ "$PHASE" = error ] && { echo "[deploy] service reported an error: $S"; exit 1; }
  sleep 10
done
END=$(date +%s)
mkdir -p "$ROOT/release"
curl -s http://127.0.0.1:3000/api/attestation | python3 -c '
import sys, json
d = json.load(sys.stdin); e = d["evidence"]
print(json.dumps({"commit": "'"$COMMIT"'", "binding_path": e["binding_path"], "cfg": e["cfg"], "root": e["root"], "binding": e["binding"],
                  "config": e["config"], "verified": d["verified"], "calibration_seconds": '"$((END-START))"'}, indent=1))' | tee "$ROOT/release/last-deploy.json"
echo "[deploy] done: commit $COMMIT"
