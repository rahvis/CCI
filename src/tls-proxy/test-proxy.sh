#!/usr/bin/env bash
# Local test of server.js: access gate, SNI certificates, ACME challenges, redirects, streaming. Needs node, curl, openssl.
#     bash src/tls-proxy/test-proxy.sh
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"
P=$((20000 + RANDOM % 20000)); HTTPS=$P; HTTPP=$((P + 1)); BACK=$((P + 2))
PASS=0; FAIL=0
ok()   { PASS=$((PASS + 1)); echo "  ok   $1"; }
bad()  { FAIL=$((FAIL + 1)); echo "  FAIL $1"; }
check(){ if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (got '$2', want '$3')"; fi; }
has()  { if printf '%s' "$2" | grep -q -- "$3"; then ok "$1"; else bad "$1 (no '$3' in: $(printf '%s' "$2" | head -c 300))"; fi; }
cleanup(){ kill "${PROXY_PID:-}" "${BACK_PID:-}" 2>/dev/null; wait 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT

mkdir -p "$T/tls" "$T/le" "$T/acme/.well-known/acme-challenge"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=self-signed-default" -keyout "$T/tls/key.pem" -out "$T/tls/cert.pem" 2>/dev/null
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=ccr.test" -addext "subjectAltName=DNS:ccr.test,DNS:www.ccr.test" \
  -keyout "$T/privkey.pem" -out "$T/fullchain.pem" 2>/dev/null
echo "token-content-123" > "$T/acme/.well-known/acme-challenge/tok_EN-1"

# backend: echoes what it received; /sse streams three events 300 ms apart
cat > "$T/backend.js" <<'JS'
require("node:http").createServer((req, res) => {
  if (req.url === "/sse") {
    res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
    let i = 0; const t = setInterval(() => { res.write(`data: ${i}\n\n`); if (++i === 3) { clearInterval(t); res.end(); } }, 300);
    return;
  }
  let body = ""; req.on("data", (c) => (body += c)); req.on("end", () => {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ method: req.method, url: req.url, cookie: req.headers.cookie || null, body }));
  });
}).listen(Number(process.argv[2]), "127.0.0.1");
JS
node "$T/backend.js" "$BACK" & BACK_PID=$!

PW='fixture-pw-7Q'   # a test fixture, not the password of any deployment
HASH=$(printf '%s' "$PW" | openssl dgst -sha256 -r | cut -c1-64)
start_proxy() { # extra env as arguments
  kill "${PROXY_PID:-}" 2>/dev/null; wait "${PROXY_PID:-}" 2>/dev/null
  env TLS_DIR="$T/tls" BACKEND_PORT="$BACK" HTTPS_PORT="$HTTPS" HTTP_PORT="$HTTPP" BIND=127.0.0.1 ACME_WEBROOT="$T/acme" \
      DOMAINS=ccr.test,www.ccr.test CANONICAL_HOST=ccr.test DOMAIN_CERT_DIR="$T/le" "$@" node "$HERE/server.js" > "$T/proxy.log" 2>&1 &
  PROXY_PID=$!
  for _ in $(seq 1 50); do curl -sk -o /dev/null "https://127.0.0.1:$HTTPS/robots.txt" && return 0; sleep 0.1; done
  echo "proxy did not start:"; cat "$T/proxy.log"; exit 1
}
U="https://127.0.0.1:$HTTPS"
C=(curl -sk -m 10)

echo "== gate on (loopback not trusted, as for a remote browser)"
start_proxy GATE_PASSWORD_SHA256="$HASH" GATE_SECRET=test-secret GATE_TRUST_LOOPBACK=0
check "page navigation without cookie -> 303"          "$("${C[@]}" -o /dev/null -w '%{http_code}' -H 'Accept: text/html' "$U/chat?x=1")" 303
check "... to the login page with next="              "$("${C[@]}" -o /dev/null -w '%{redirect_url}' -H 'Accept: text/html' "$U/chat?x=1")" "$U/__ccr/login?next=%2Fchat%3Fx%3D1"
check "API call without cookie -> 401"                "$("${C[@]}" -o /dev/null -w '%{http_code}' -X POST -d '{}' "$U/api/chat")" 401
check "static asset without cookie -> 401"            "$("${C[@]}" -o /dev/null -w '%{http_code}' "$U/_next/static/x.js")" 401
has   "login page has a password form"                "$("${C[@]}" "$U/__ccr/login?next=/chat")" 'type="password"'
has   "login page keeps next"                         "$("${C[@]}" "$U/__ccr/login?next=/chat")" 'name="next" value="/chat"'
has   "login page is not indexed"                     "$("${C[@]}" -D - -o /dev/null "$U/__ccr/login")" 'X-Robots-Tag: noindex'
check "wrong password -> 401"                         "$("${C[@]}" -o /dev/null -w '%{http_code}' -d 'password=fixture-pw-7q&next=/' "$U/__ccr/login")" 401
has   "wrong password says so"                        "$("${C[@]}" -d 'password=wrong&next=/' "$U/__ccr/login")" 'Incorrect password'
R=$("${C[@]}" -D - -o /dev/null -d "password=$PW&next=%2Fchat" "$U/__ccr/login")
has   "right password -> 303"                         "$R" 'HTTP/1.1 303'
has   "... back to next"                              "$R" 'Location: /chat'
has   "... sets an HttpOnly Secure cookie"            "$R" 'Set-Cookie: ccr_gate=.*HttpOnly; Secure; SameSite=Lax'
TOKEN=$(printf '%s' "$R" | sed -n 's/^Set-Cookie: ccr_gate=\([^;]*\).*/\1/p' | tr -d '\r')
B=$("${C[@]}" -H "Cookie: theme=dark; ccr_gate=$TOKEN; lang=en" "$U/api/hello?q=1")
has   "with cookie the request reaches the app"       "$B" '"url":"/api/hello?q=1"'
has   "... with the app's cookies"                     "$B" '"cookie":"theme=dark; lang=en"'
check "... but not the gate cookie"                   "$(printf '%s' "$B" | grep -c ccr_gate)" 0
B=$("${C[@]}" -H "Cookie: ccr_gate=$TOKEN" -X POST -H 'Content-Type: application/json' -d '{"m":"hi"}' "$U/api/chat")
has   "POST body is forwarded"                        "$B" '"body":"{\\"m\\":\\"hi\\"}"'
START=$(date +%s); S=$("${C[@]}" -N -H "Cookie: ccr_gate=$TOKEN" "$U/sse"); END=$(date +%s)
check "SSE stream arrives complete"                   "$(printf '%s' "$S" | grep -c '^data:')" 3
TAMPER="${TOKEN%?}A"; [ "$TAMPER" = "$TOKEN" ] && TAMPER="${TOKEN%?}B"
check "tampered cookie -> 401"                        "$("${C[@]}" -o /dev/null -w '%{http_code}' -H "Cookie: ccr_gate=$TAMPER" "$U/api/x")" 401
check "cookie from another secret -> 401"             "$("${C[@]}" -o /dev/null -w '%{http_code}' -H "Cookie: ccr_gate=9999999999.$(printf 'x%.0s' $(seq 1 43))" "$U/api/x")" 401
R=$("${C[@]}" -D - -o /dev/null -d "password=$PW&next=%2F%2Fevil.example" "$U/__ccr/login")
has   "next=//evil is replaced by /"                  "$R" 'Location: /'
has   "logout clears the cookie"                      "$("${C[@]}" -D - -o /dev/null "$U/__ccr/logout")" 'ccr_gate=; Max-Age=0'
has   "robots.txt disallows crawling"                 "$("${C[@]}" "$U/robots.txt")" 'Disallow: /'

echo "== canonical host and certificates (SNI)"
check "www -> canonical host"                         "$("${C[@]}" -o /dev/null -w '%{redirect_url}' --resolve "www.ccr.test:$HTTPS:127.0.0.1" "https://www.ccr.test:$HTTPS/a?b=1")" "https://ccr.test/a?b=1"
subj(){ openssl s_client -connect "127.0.0.1:$HTTPS" $1 </dev/null 2>/dev/null | openssl x509 -noout -subject 2>/dev/null | sed 's/.*CN *= *//'; }
check "before a CA cert exists: ccr.test gets the default" "$(subj '-servername ccr.test')" self-signed-default
cp "$T/privkey.pem" "$T/fullchain.pem" "$T/le/"; kill -HUP "$PROXY_PID"; sleep 0.5
check "after SIGHUP: ccr.test gets its certificate"   "$(subj '-servername ccr.test')" ccr.test
check "www.ccr.test too"                              "$(subj '-servername www.ccr.test')" ccr.test
check "other names get the default"                   "$(subj '-servername other.test')" self-signed-default
check "no SNI (bare IP) gets the default"             "$(subj '-noservername')" self-signed-default

echo "== plain HTTP"
check "ACME challenge is served"                      "$(curl -s -m 5 "http://127.0.0.1:$HTTPP/.well-known/acme-challenge/tok_EN-1")" token-content-123
check "unknown challenge -> 404"                      "$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$HTTPP/.well-known/acme-challenge/nope")" 404
check "path traversal is not a token"                 "$(curl -s -m 5 -o /dev/null -w '%{http_code}' --path-as-is "http://127.0.0.1:$HTTPP/.well-known/acme-challenge/../../x")" 301
check "everything else -> https"                      "$(curl -s -m 5 -o /dev/null -w '%{redirect_url}' -H 'Host: ccr.test' "http://127.0.0.1:$HTTPP/x")" "https://ccr.test/x"
check "www over http -> canonical https"              "$(curl -s -m 5 -o /dev/null -w '%{redirect_url}' -H 'Host: www.ccr.test' "http://127.0.0.1:$HTTPP/x")" "https://ccr.test/x"

echo "== throttling"
PIDS=(); for _ in $(seq 1 20); do "${C[@]}" -o /dev/null -d 'password=no' "$U/__ccr/login" & PIDS+=($!); done; wait "${PIDS[@]}"
check "21st failure in 15 min -> 429"                 "$("${C[@]}" -o /dev/null -w '%{http_code}' -d 'password=no' "$U/__ccr/login")" 429

echo "== loopback trusted (default) and gate off"
start_proxy GATE_PASSWORD_SHA256="$HASH" GATE_SECRET=test-secret
check "requests from the VM itself bypass the gate"   "$("${C[@]}" -o /dev/null -w '%{http_code}' "$U/api/x")" 200
start_proxy
check "without GATE_PASSWORD_SHA256 there is no gate"  "$("${C[@]}" -o /dev/null -w '%{http_code}' -H 'Accept: text/html' "$U/")" 200
kill "$PROXY_PID" 2>/dev/null; wait "$PROXY_PID" 2>/dev/null
env TLS_DIR="$T/tls" HTTPS_PORT="$HTTPS" HTTP_PORT="$HTTPP" BIND=127.0.0.1 GATE_PASSWORD_SHA256=not-a-hash node "$HERE/server.js" >/dev/null 2>&1
check "a malformed hash refuses to start"             "$?" 1

echo "passed $PASS, failed $FAIL"
[ "$FAIL" -eq 0 ]
