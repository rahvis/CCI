// Headless-browser smoke test of the demo UI.
//   npm i && npx playwright install chromium
//   node ui-smoke.mjs https://20.127.95.200 out_dir "book a flight to boston|what is the capital of mongolia"
// Waits for the in-enclave calibration ceremony, sends the queries, checks the verification badge and opens the proof modal.
// The demo uses a self-signed certificate for a bare IP, hence ignoreHTTPSErrors. Behind the access gate, set CCR_DEMO_PASSWORD.
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";

const base = process.argv[2] || "http://localhost:3000";
const outDir = process.argv[3] || "ui-smoke-out";
const queries = (process.argv[4] || "book a flight to boston|what is the capital of mongolia").split("|");
mkdirSync(outDir, { recursive: true });
const errors = [];
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, ignoreHTTPSErrors: true });
const page = await ctx.newPage();
page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
page.on("console", (m) => { if (m.type() === "error") errors.push(`console: ${m.text().slice(0, 200)}`); });
await page.goto(base);
// The public demo sits behind an access gate (src/tls-proxy/server.js): log in with CCR_DEMO_PASSWORD when it answers.
if (await page.locator('form[action="/__ccr/login"]').count()) {
  if (!process.env.CCR_DEMO_PASSWORD) throw new Error("the demo asks for its access password: set CCR_DEMO_PASSWORD");
  await page.fill('input[name="password"]', process.env.CCR_DEMO_PASSWORD);
  await Promise.all([page.waitForURL((u) => !u.pathname.startsWith("/__ccr/")), page.click('button[type="submit"]')]);
}
await page.screenshot({ path: `${outDir}/00-start.png` });
await page.waitForFunction(() => /MAA Session Active|Local dev/.test(document.body.innerText), null, { timeout: 1_800_000, polling: 3000 });
const report = { base, queries: [], errors };
const BADGE = /Enclave Verified|Unverified Host|Verification Failed/;
let n = 1;
for (const q of queries) {
  const ta = page.locator("textarea");
  await ta.fill(q);
  await ta.press("Enter");
  await page.waitForFunction((k) => [...document.querySelectorAll("button")].filter((b) => /Enclave Verified|Unverified Host|Verification Failed/.test(b.innerText)).length >= k, n, { timeout: 900_000, polling: 2000 });
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${outDir}/${String(n).padStart(2, "0")}-result.png`, fullPage: true });
  const badges = await page.locator("button").filter({ hasText: BADGE }).allInnerTexts();
  const card = await page.locator("text=/I don.t know|Routed to|Conformal set/").allInnerTexts();
  report.queries.push({ query: q, badge: badges.at(-1)?.trim(), card: card.at(-1)?.slice(0, 80) });
  n++;
}
await page.locator("button").filter({ hasText: BADGE }).first().click();
await page.waitForTimeout(1200);
await page.screenshot({ path: `${outDir}/modal.png` });
report.modal = (await page.locator("[role=dialog]").innerText()).slice(0, 3000);
writeFileSync(`${outDir}/report.json`, JSON.stringify(report, null, 1));
console.log(JSON.stringify(report, null, 1));
await browser.close();
process.exit(errors.length ? 1 : 0);
