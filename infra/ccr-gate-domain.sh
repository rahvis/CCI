#!/usr/bin/env bash
# Access gate and public domain for the CCR demo (run on the VM as root). Transport only: nothing here touches the attested service
# (src/webapp), its configuration digest or its certificates. Settings live in /etc/cci/tls-proxy.env (root only), which also
# survives redeploys; the proxy itself (src/tls-proxy/server.js) is installed by deploy-ccr.sh.
#
#   sudo infra/ccr-gate-domain.sh gate
#       Sets the access password. It is asked for interactively (or given as CCR_GATE_PASSWORD_SHA256=<sha256 hex> in the
#       environment); only its SHA-256 is stored. Browsers must then enter it once; requests from the VM itself are not gated.
#   sudo CCR_PUBLIC_IP=<ip> infra/ccr-gate-domain.sh domain demo.example.org [www.demo.example.org ...]
#       Serves ACME challenges and enables a timer that obtains (or extends) a Let's Encrypt certificate for each name as soon as
#       its DNS A record points to this VM, so the DNS records can be added before or after this step. certbot renews it and the
#       proxy re-reads it without dropping connections. The first name is canonical; the others redirect to it.
#   sudo infra/ccr-gate-domain.sh status
#   sudo infra/ccr-gate-domain.sh gate-off
set -euo pipefail
ENV_FILE=/etc/cci/tls-proxy.env
DROPIN=/etc/systemd/system/cci-tls-proxy.service.d/gate-domain.conf
WEBROOT=/var/www/acme
ISSUER=/usr/local/sbin/ccr-domain-cert
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }

set_kv() { # KEY VALUE: replace or append in the environment file
  mkdir -p "$(dirname "$ENV_FILE")"; touch "$ENV_FILE"; chmod 600 "$ENV_FILE"
  grep -v "^$1=" "$ENV_FILE" > "$ENV_FILE.tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE.tmp"; mv "$ENV_FILE.tmp" "$ENV_FILE"; chmod 600 "$ENV_FILE"
}
get_kv() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -1 || true; }
dropin() {
  mkdir -p "$(dirname "$DROPIN")"
  cat > "$DROPIN" <<'UNIT'
[Service]
EnvironmentFile=-/etc/cci/tls-proxy.env
ExecReload=/bin/kill -HUP $MAINPID
UNIT
  systemctl daemon-reload
}

cmd="${1:-status}"; shift || true
case "$cmd" in
gate)
  HASH="${CCR_GATE_PASSWORD_SHA256:-}"
  if [ -z "$HASH" ]; then
    read -rsp "Access password: " P1; echo; read -rsp "Repeat: " P2; echo
    [ -n "$P1" ] && [ "$P1" = "$P2" ] || { echo "empty or not repeated identically"; exit 1; }
    HASH=$(printf '%s' "$P1" | sha256sum | cut -c1-64); unset P1 P2
  fi
  [[ "$HASH" =~ ^[0-9a-f]{64}$ ]] || { echo "CCR_GATE_PASSWORD_SHA256 must be 64 lowercase hex characters"; exit 1; }
  set_kv GATE_PASSWORD_SHA256 "$HASH"
  [ -n "$(get_kv GATE_SECRET)" ] || set_kv GATE_SECRET "$(openssl rand -hex 32)"   # signs the session cookies; kept across restarts
  dropin; systemctl restart cci-tls-proxy
  echo "access gate on (password SHA-256 ${HASH:0:8}...); sessions last 7 days"
  ;;
gate-off)
  set_kv GATE_PASSWORD_SHA256 ""; dropin; systemctl restart cci-tls-proxy; echo "access gate off"
  ;;
domain)
  [ "$#" -ge 1 ] || { echo "usage: $0 domain NAME [NAME ...]"; exit 1; }
  IP="${CCR_PUBLIC_IP:-$(curl -s -m 5 -H Metadata:true --noproxy '*' \
        'http://169.254.169.254/metadata/instance/network/interface/0/ipv4/ipAddress/0/publicIpAddress?api-version=2021-02-01&format=text' || true)}"
  [[ "$IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "cannot tell this VM's public IP: set CCR_PUBLIC_IP"; exit 1; }
  command -v certbot >/dev/null || { apt-get update -qq; apt-get install -y -qq certbot; }
  mkdir -p "$WEBROOT/.well-known/acme-challenge"
  NAMES=$(printf '%s\n' "$@" | tr 'A-Z' 'a-z' | paste -sd, -)
  set_kv DOMAINS "$NAMES"; set_kv CANONICAL_HOST "${NAMES%%,*}"; set_kv DOMAIN_CERT_DIR "/etc/letsencrypt/live/${NAMES%%,*}"
  set_kv ACME_WEBROOT "$WEBROOT"; set_kv PUBLIC_IP "$IP"
  cat > "$ISSUER" <<'ISSUE'
#!/usr/bin/env bash
# Obtains or extends the Let's Encrypt certificate for the public names that resolve to this VM (run by ccr-domain-cert.timer).
set -uo pipefail
ENV_FILE=/etc/cci/tls-proxy.env; STATE=/var/lib/ccr-domain-cert; mkdir -p "$STATE"
kv() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -1; }
DOMAINS=$(kv DOMAINS); IP=$(kv PUBLIC_IP); WEBROOT=$(kv ACME_WEBROOT); CERT_DIR=$(kv DOMAIN_CERT_DIR); FIRST=${DOMAINS%%,*}
[ -n "$DOMAINS" ] && [ -n "$IP" ] || { echo "DOMAINS or PUBLIC_IP missing in $ENV_FILE"; exit 1; }
# Let's Encrypt allows 5 failed validations per name and hour: wait an hour after a failure
if [ -f "$STATE/last-failure" ] && [ $(( $(date +%s) - $(cat "$STATE/last-failure") )) -lt 3600 ]; then echo "waiting after a failed attempt"; exit 0; fi
have=$( [ -f "$CERT_DIR/fullchain.pem" ] && openssl x509 -in "$CERT_DIR/fullchain.pem" -noout -ext subjectAltName 2>/dev/null | grep -o 'DNS:[^, ]*' | cut -c5- || true)
ready=(); pending=()
IFS=, read -ra NAMES <<< "$DOMAINS"
for n in "${NAMES[@]}"; do
  ips=$(getent ahostsv4 "$n" | awk '{print $1}' | sort -u | paste -sd' ' -)
  if [ "$ips" = "$IP" ]; then ready+=("$n"); else pending+=("$n -> ${ips:-no A record yet}"); fi
done
missing=(); for n in "${ready[@]}"; do printf '%s\n' "$have" | grep -qx "$n" || missing+=("$n"); done
if [ "${#ready[@]}" -eq 0 ]; then echo "waiting for DNS (want $IP): ${pending[*]}"; exit 0; fi
if [ "${#missing[@]}" -gt 0 ]; then
  args=(); for n in $(printf '%s\n' "${ready[@]}" $have | sort -u); do args+=(-d "$n"); done
  echo "requesting a certificate for: ${args[*]}"
  if certbot certonly --webroot -w "$WEBROOT" --cert-name "$FIRST" --expand --non-interactive --agree-tos \
       --register-unsafely-without-email "${args[@]}"; then
    rm -f "$STATE/last-failure"; systemctl reload cci-tls-proxy; echo "certificate installed"
  else
    date +%s > "$STATE/last-failure"; echo "certbot failed; retrying in an hour"; exit 0
  fi
fi
if [ "${#pending[@]}" -eq 0 ]; then echo "every name has a certificate; certbot renews it"; systemctl disable --now ccr-domain-cert.timer; else echo "still waiting for: ${pending[*]}"; fi
ISSUE
  chmod 755 "$ISSUER"
  mkdir -p /etc/letsencrypt/renewal-hooks/deploy
  printf '#!/bin/sh\n# re-read the renewed certificate without dropping connections\nsystemctl reload cci-tls-proxy\n' > /etc/letsencrypt/renewal-hooks/deploy/cci-tls-proxy-reload.sh
  chmod 755 /etc/letsencrypt/renewal-hooks/deploy/cci-tls-proxy-reload.sh
  cat > /etc/systemd/system/ccr-domain-cert.service <<UNIT
[Unit]
Description=Let's Encrypt certificate for the CCR demo once its DNS points to this VM
After=network-online.target cci-tls-proxy.service
[Service]
Type=oneshot
ExecStart=$ISSUER
UNIT
  cat > /etc/systemd/system/ccr-domain-cert.timer <<'UNIT'
[Unit]
Description=Check every 10 minutes whether the CCR demo's DNS points to this VM
[Timer]
OnBootSec=2min
OnUnitActiveSec=10min
Unit=ccr-domain-cert.service
[Install]
WantedBy=timers.target
UNIT
  dropin; systemctl restart cci-tls-proxy
  systemctl enable --now ccr-domain-cert.timer >/dev/null 2>&1
  systemctl start ccr-domain-cert.service || true
  journalctl -u ccr-domain-cert.service -n 3 --no-pager -o cat || true
  ;;
status)
  echo "proxy: $(systemctl is-active cci-tls-proxy)   gate: $( [ -n "$(get_kv GATE_PASSWORD_SHA256)" ] && echo on || echo off)   names: $(get_kv DOMAINS)"
  echo "certificate timer: $(systemctl is-active ccr-domain-cert.timer 2>/dev/null || true)"
  D=$(get_kv DOMAIN_CERT_DIR)
  [ -n "$D" ] && [ -f "$D/fullchain.pem" ] && openssl x509 -in "$D/fullchain.pem" -noout -subject -enddate -ext subjectAltName 2>/dev/null || echo "no CA certificate yet"
  ;;
*) echo "usage: $0 gate|gate-off|domain NAME...|status"; exit 1 ;;
esac
