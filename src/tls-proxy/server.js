// Minimal, dependency-free TLS-terminating reverse proxy in front of the Next.js app (127.0.0.1:3000).
//
// Why it exists: the confidential-inference UI checks every response client-side with Web Crypto (`crypto.subtle`), and browsers expose
// Web Crypto only in "secure contexts" (HTTPS, or localhost). The proxy terminates TLS and streams every request, including SSE,
// unbuffered to the app. It uses Node core modules only.
//
// What it does
//   * HTTPS on :443 with SNI. The public names in DOMAINS get the CA-issued certificate in DOMAIN_CERT_DIR (Let's Encrypt; renewed by
//     certbot and re-read on SIGHUP, i.e. `systemctl reload cci-tls-proxy`, without dropping connections). Every other name, including
//     the bare IP address, gets the self-signed certificate in TLS_DIR.
//   * HTTP on :80 answers ACME HTTP-01 challenges from ACME_WEBROOT and redirects everything else to HTTPS.
//   * Optional access gate. When GATE_PASSWORD_SHA256 is set, a browser has to enter the access password once; it then holds a signed,
//     HttpOnly cookie for GATE_MAX_AGE seconds. Neither this file nor the repository contains the password: the VM's environment file
//     holds its SHA-256 (see infra/ccr-gate-domain.sh). Requests from the VM itself (loopback) bypass the gate unless
//     GATE_TRUST_LOOPBACK=0, so the on-VM evaluation harness and health checks keep working.
//   * With CANONICAL_HOST set, the other public names (e.g. www.) redirect to it.
// All of this is transport. Nothing here changes the attested service (src/webapp), its configuration digest or its response
// certificates, and the standalone verifier does not depend on the proxy.
"use strict";
const https = require("node:https");
const http = require("node:http");
const tls = require("node:tls");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");

const env = process.env;
const TLS_DIR = env.TLS_DIR || "/opt/cci/tls";
const BACKEND_HOST = env.BACKEND_HOST || "127.0.0.1";
const BACKEND_PORT = Number(env.BACKEND_PORT || 3000);
const HTTPS_PORT = Number(env.HTTPS_PORT || 443);
const HTTP_PORT = Number(env.HTTP_PORT || 80);
const BIND = env.BIND || "0.0.0.0";
const DOMAINS = (env.DOMAINS || "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
const DOMAIN_CERT_DIR = env.DOMAIN_CERT_DIR || "";
const CANONICAL_HOST = (env.CANONICAL_HOST || "").trim().toLowerCase();
const ACME_WEBROOT = env.ACME_WEBROOT || "/var/www/acme";

const GATE_HASH = (env.GATE_PASSWORD_SHA256 || "").trim().toLowerCase();
if (GATE_HASH && !/^[0-9a-f]{64}$/.test(GATE_HASH)) {
  console.error("[gate] GATE_PASSWORD_SHA256 must be 64 hex characters; refusing to start without the gate it asks for");
  process.exit(1);
}
const GATE_ON = GATE_HASH.length === 64;
const GATE_SECRET = env.GATE_SECRET || crypto.randomBytes(32).toString("hex"); // random: sessions end when the process restarts
const GATE_MAX_AGE = Number(env.GATE_MAX_AGE || 7 * 24 * 3600);
const GATE_TRUST_LOOPBACK = env.GATE_TRUST_LOOPBACK !== "0";
const GATE_COOKIE = "ccr_gate";
const GATE_PREFIX = "/__ccr";

// ---- TLS: self-signed default + CA certificate for the public names (SNI) ----------------------------------------------------------
const defaultPair = { key: fs.readFileSync(path.join(TLS_DIR, "key.pem")), cert: fs.readFileSync(path.join(TLS_DIR, "cert.pem")) };
let domainContext = null;
function loadDomainCertificate() {
  if (!DOMAIN_CERT_DIR || DOMAINS.length === 0) return;
  try {
    domainContext = tls.createSecureContext({
      key: fs.readFileSync(path.join(DOMAIN_CERT_DIR, "privkey.pem")),
      cert: fs.readFileSync(path.join(DOMAIN_CERT_DIR, "fullchain.pem")),
    });
    console.log(`[tls] CA certificate for ${DOMAINS.join(", ")} loaded from ${DOMAIN_CERT_DIR}`);
  } catch (err) {
    domainContext = null;
    console.log(err.code === "ENOENT" ? `[tls] no certificate in ${DOMAIN_CERT_DIR} yet: every name gets the self-signed certificate`
                                      : `[tls] cannot load ${DOMAIN_CERT_DIR}: ${err.message}`);
  }
}
loadDomainCertificate();
process.on("SIGHUP", loadDomainCertificate);
// Browsers send no SNI for an IP address, so the bare-IP URL always gets the default (self-signed) certificate.
const sniCallback = (servername, cb) => cb(null, domainContext && DOMAINS.includes(String(servername).toLowerCase()) ? domainContext : undefined);

// ---- helpers -------------------------------------------------------------------------------------------------------------------------
// Hop-by-hop headers describe one TCP connection, not the message, so a proxy must not forward them (RFC 9110, 7.6.1).
// Forwarding the client's `Connection: close` while re-using the socket to the app made the app's HTTP parser reject the next
// request on that socket (the SSE route answers `Connection: keep-alive`), which showed up as an empty 400 on every second
// request of clients that send `Connection: close` (curl, Python urllib). A fresh connection per request avoids the whole class.
const HOP_BY_HOP = new Set(["connection", "keep-alive", "proxy-connection", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"]);
const withoutHopByHop = (headers) => Object.fromEntries(Object.entries(headers).filter(([k]) => !HOP_BY_HOP.has(k.toLowerCase())));
const backendAgent = new http.Agent({ keepAlive: false });
const hostOf = (req) => String(req.headers.host || "").toLowerCase().replace(/:\d+$/, "");
const isLoopback = (addr) => addr === "127.0.0.1" || addr === "::1" || addr === "::ffff:127.0.0.1";
const PAGE_HEADERS = { "Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer" };

function send(res, status, type, body, extra = {}) {
  res.writeHead(status, { "Content-Type": type, "Content-Length": Buffer.byteLength(body), ...extra });
  res.end(body);
}

function readBody(req, limit) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on("data", (c) => {
      size += c.length;
      if (size > limit) { reject(new Error("body too large")); req.destroy(); } else chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

// ---- access gate -----------------------------------------------------------------------------------------------------------------------
const sign = (exp) => crypto.createHmac("sha256", GATE_SECRET).update(`ccr-gate:${exp}`).digest("base64url");
const issueToken = () => { const exp = Math.floor(Date.now() / 1000) + GATE_MAX_AGE; return `${exp}.${sign(exp)}`; };
function tokenValid(token) {
  const m = /^(\d{1,12})\.([A-Za-z0-9_-]{43})$/.exec(token || "");
  if (!m || Number(m[1]) < Date.now() / 1000) return false;
  const got = Buffer.from(m[2]), want = Buffer.from(sign(m[1]));
  return got.length === want.length && crypto.timingSafeEqual(got, want);
}
function cookie(req, name) {
  for (const part of String(req.headers.cookie || "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === name) return part.slice(i + 1).trim();
  }
  return "";
}
function passwordOk(password) {
  const got = crypto.createHash("sha256").update(String(password), "utf8").digest();
  return crypto.timingSafeEqual(got, Buffer.from(GATE_HASH, "hex"));
}
// only same-site paths may follow a login (no open redirect)
const safeNext = (n) => (typeof n === "string" && n.startsWith("/") && !n.startsWith("//") && !n.startsWith("/\\") && !n.startsWith(GATE_PREFIX) && n.length < 2048 ? n : "/");

// a slow brake on password guessing: 20 failures per address and 15 minutes
const failures = new Map();
const FAIL_WINDOW_MS = 15 * 60 * 1000, FAIL_MAX = 20;
const throttled = (ip) => { const f = failures.get(ip); return Boolean(f && f.until > Date.now() && f.n >= FAIL_MAX); };
function noteFailure(ip) {
  const now = Date.now(), f = failures.get(ip);
  if (!f || f.until <= now) failures.set(ip, { n: 1, until: now + FAIL_WINDOW_MS }); else f.n += 1;
  if (failures.size > 10000) failures.clear();
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
function loginPage(next, error) {
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>CCR demo: access</title>
<style>
:root{color-scheme:light dark;--bg:#fdfbf7;--card:#fff;--ink:#1c2430;--muted:#5d6878;--line:#e6e0d6;--accent:#0f2b46;--on-accent:#fff;--err:#b42318}
@media (prefers-color-scheme:dark){:root{--bg:#11151b;--card:#1a2029;--ink:#e8ecf1;--muted:#9aa5b4;--line:#2a3340;--accent:#9cc0e6;--on-accent:#0d1117;--err:#f97066}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:16px;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{width:100%;max-width:380px;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:28px}
h1{font-size:1.15rem;margin:0 0 6px}
p{margin:0 0 18px;color:var(--muted);font-size:.95rem}
label{display:block;font-size:.85rem;margin-bottom:6px}
input{width:100%;padding:11px 12px;border:1px solid var(--line);border-radius:10px;background:transparent;color:inherit;font:inherit}
input:focus{outline:2px solid var(--accent);outline-offset:1px}
button{margin-top:14px;width:100%;padding:11px;border:0;border-radius:10px;background:var(--accent);color:var(--on-accent);font:inherit;font-weight:600;cursor:pointer}
.err{color:var(--err);font-size:.9rem;margin:10px 0 0}
</style></head>
<body><main>
<h1>Certified Conformal Routing</h1>
<p>This research demo is password-protected. Enter the access password to continue.</p>
<form method="post" action="${GATE_PREFIX}/login">
<input type="hidden" name="next" value="${esc(next)}">
<label for="pw">Access password</label>
<input id="pw" name="password" type="password" autocomplete="current-password" required autofocus>
${error ? `<p class="err" role="alert">${esc(error)}</p>` : ""}
<button type="submit">Continue</button>
</form>
</main></body></html>
`;
}

function gateRoute(req, res) {
  const u = new URL(req.url || "/", "https://gate.invalid");
  if (u.pathname === `${GATE_PREFIX}/login` && (req.method === "GET" || req.method === "HEAD")) {
    send(res, 200, "text/html; charset=utf-8", loginPage(safeNext(u.searchParams.get("next")), ""), PAGE_HEADERS);
    return;
  }
  if (u.pathname === `${GATE_PREFIX}/login` && req.method === "POST") {
    const ip = req.socket.remoteAddress || "";
    if (throttled(ip)) {
      req.resume();
      send(res, 429, "text/html; charset=utf-8", loginPage("/", "Too many attempts. Try again in 15 minutes."), PAGE_HEADERS);
      return;
    }
    readBody(req, 4096).then((body) => {
      const form = new URLSearchParams(body);
      const next = safeNext(form.get("next"));
      if (passwordOk(form.get("password") || "")) {
        failures.delete(ip);
        res.writeHead(303, { Location: next, "Set-Cookie": `${GATE_COOKIE}=${issueToken()}; Max-Age=${GATE_MAX_AGE}; Path=/; HttpOnly; Secure; SameSite=Lax`, ...PAGE_HEADERS });
        res.end();
        console.log("[gate] login ok");
      } else {
        noteFailure(ip);
        console.log("[gate] login failed");
        setTimeout(() => send(res, 401, "text/html; charset=utf-8", loginPage(next, "Incorrect password."), PAGE_HEADERS), 600);
      }
    }, () => { if (!res.headersSent) send(res, 413, "text/plain; charset=utf-8", "Request too large"); });
    return;
  }
  if (u.pathname === `${GATE_PREFIX}/logout`) {
    res.writeHead(303, { Location: `${GATE_PREFIX}/login`, "Set-Cookie": `${GATE_COOKIE}=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax`, ...PAGE_HEADERS });
    res.end();
    return;
  }
  send(res, 404, "text/plain; charset=utf-8", "Not found");
}

function deny(req, res) {
  req.resume();
  const navigation = (req.method === "GET" || req.method === "HEAD") && /text\/html/.test(String(req.headers.accept || ""));
  if (navigation) {
    res.writeHead(303, { Location: `${GATE_PREFIX}/login?next=${encodeURIComponent(req.url || "/")}`, ...PAGE_HEADERS });
    res.end();
  } else {
    send(res, 401, "application/json", JSON.stringify({ error: "access password required", login: `${GATE_PREFIX}/login` }), PAGE_HEADERS);
  }
}

// ---- proxying ----------------------------------------------------------------------------------------------------------------------------
function forwardedHeaders(req) {
  const headers = withoutHopByHop(req.headers);
  if (headers.cookie) { // the gate's own cookie is not the app's business
    const kept = String(headers.cookie).split(";").map((s) => s.trim()).filter((s) => s && !s.startsWith(`${GATE_COOKIE}=`));
    if (kept.length) headers.cookie = kept.join("; "); else delete headers.cookie;
  }
  return headers;
}

function proxy(req, res) {
  const proxyReq = http.request(
    { host: BACKEND_HOST, port: BACKEND_PORT, path: req.url, method: req.method, headers: forwardedHeaders(req), agent: backendAgent },
    (proxyRes) => {
      res.writeHead(proxyRes.statusCode || 502, withoutHopByHop(proxyRes.headers));
      proxyRes.pipe(res, { end: true });
    },
  );
  proxyReq.on("error", (err) => {
    if (!res.headersSent) res.writeHead(502, { "Content-Type": "text/plain" });
    res.end(`Bad gateway: ${err.message}`);
  });
  req.pipe(proxyReq, { end: true });
}

function handle(req, res) {
  const host = hostOf(req);
  if (CANONICAL_HOST && host !== CANONICAL_HOST && DOMAINS.includes(host)) {
    res.writeHead(301, { Location: `https://${CANONICAL_HOST}${req.url || "/"}` });
    res.end();
    return;
  }
  if (req.url === "/robots.txt") {
    send(res, 200, "text/plain; charset=utf-8", "User-agent: *\nDisallow: /\n");
    return;
  }
  if (GATE_ON) {
    if ((req.url || "").startsWith(`${GATE_PREFIX}/`)) { gateRoute(req, res); return; }
    const trusted = GATE_TRUST_LOOPBACK && isLoopback(req.socket.remoteAddress);
    if (!trusted && !tokenValid(cookie(req, GATE_COOKIE))) { deny(req, res); return; }
  }
  proxy(req, res);
}

https.createServer({ ...defaultPair, SNICallback: sniCallback }, handle).listen(HTTPS_PORT, BIND, () => {
  console.log(`TLS proxy listening on ${BIND}:${HTTPS_PORT} -> ${BACKEND_HOST}:${BACKEND_PORT}; access gate ${GATE_ON ? "ON" : "off"}` +
              (DOMAINS.length ? `; public names ${DOMAINS.join(", ")}` : ""));
});

// Plain HTTP: ACME HTTP-01 challenges, everything else redirects to HTTPS.
http
  .createServer((req, res) => {
    const m = /^\/\.well-known\/acme-challenge\/([A-Za-z0-9_-]{1,256})$/.exec(String(req.url || "").split("?")[0]);
    if (m) {
      fs.readFile(path.join(ACME_WEBROOT, ".well-known", "acme-challenge", m[1]), (err, data) => {
        if (err) send(res, 404, "text/plain; charset=utf-8", "Not found"); else send(res, 200, "text/plain; charset=utf-8", data.toString("utf8"));
      });
      return;
    }
    const host = hostOf(req);
    const target = CANONICAL_HOST && DOMAINS.includes(host) ? CANONICAL_HOST : host;
    res.writeHead(301, { Location: `https://${target}${req.url || "/"}` });
    res.end();
  })
  .listen(HTTP_PORT, BIND, () => {
    console.log(`HTTP on ${BIND}:${HTTP_PORT}: ACME challenges from ${ACME_WEBROOT}, everything else -> HTTPS`);
  });
