// Screenshots of the deployed chat UI for the paper's appendix, taken from the LIVE service in the confidential VM.
//   node paper-screenshots.mjs https://20.127.95.200 OUT_DIR [CSS_WIDTH]
//
// Sizing follows the IEEE Author Center graphics rules: raster images > 300 dpi at print size, figures one column (3.5 in) or two
// columns (7.16 in) wide, text in figures about 9-10 pt. The UI's message text is 15 CSS px, so a 3.5-in column can hold at most
// ~390 CSS px for 9-10 pt text: the phone viewport (390 x 844 CSS px, the most common phone width) is captured at device scale 3,
// i.e. 1170 px across a 3.5-in column = 334 dpi. At 430 CSS px (large phone) the text prints at about 8.8 pt and 1290 px give 369 dpi. Each crop is the full viewport width (so every panel has the same scale) and spans one
// exchange (user message to verification badge). The verification dialog is captured in a taller viewport so that nothing is clipped.
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";

const base = process.argv[2] || "https://20.127.95.200";
const out = process.argv[3] || "paper-screenshots";
mkdirSync(out, { recursive: true });
const W = Number(process.argv[4] || 390), H = 1000, DSF = 3;   // CSS width: 390 (default) or 430 (large phone), see the header
const BADGE = /Enclave Verified|Unverified Host|Verification Failed/;
const meta = { base, viewport: { width: W, height: H }, deviceScaleFactor: DSF, taken: new Date().toISOString(), shots: [] };
const browser = await chromium.launch();

async function newPage(width = W, height = H, dsf = DSF) {
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: dsf, ignoreHTTPSErrors: true, colorScheme: "light",
                                         isMobile: width < 768, hasTouch: width < 768 });
  const page = await ctx.newPage();
  await page.goto(base);
  // The public demo sits behind an access gate (src/tls-proxy/server.js): log in with CCR_DEMO_PASSWORD when it answers.
  if (await page.locator('form[action="/__ccr/login"]').count()) {
    if (!process.env.CCR_DEMO_PASSWORD) throw new Error("the demo asks for its access password: set CCR_DEMO_PASSWORD");
    await page.fill('input[name="password"]', process.env.CCR_DEMO_PASSWORD);
    await Promise.all([page.waitForURL((u) => !u.pathname.startsWith("/__ccr/")), page.click('button[type="submit"]')]);
  }
  await page.waitForFunction(() => /MAA Session Active|Enclave Key Bound|Local dev/.test(document.body.innerText), null, { timeout: 600_000, polling: 2000 });
  return page;
}

async function ask(page, text) {
  const before = await page.locator("button").filter({ hasText: BADGE }).count();
  const ta = page.locator("textarea");
  await ta.fill(text);
  await ta.press("Enter");
  await page.waitForFunction((k) => [...document.querySelectorAll("button")].filter((b) => /Enclave Verified|Unverified Host|Verification Failed/.test(b.innerText)).length > k,
                             before, { timeout: 300_000, polling: 1000 });
  await page.waitForTimeout(2000);          // let the card animations settle
}

// clip = full width, from the top of the last user message to the bottom of the last assistant message (+ margin)
async function shotLastExchange(page, file, label) {
  const box = await page.evaluate(() => {
    const rows = [...document.querySelectorAll("div.flex.justify-end, div.flex.justify-start")].filter((el) => el.offsetParent !== null);
    const user = [...rows].reverse().find((el) => el.classList.contains("justify-end"));
    const bot = [...rows].reverse().find((el) => el.classList.contains("justify-start"));
    const a = user.getBoundingClientRect(), b = bot.getBoundingClientRect();
    return { top: Math.min(a.top, b.top), bottom: Math.max(a.bottom, b.bottom) };
  });
  const pad = 14;
  const clip = { x: 0, y: Math.max(0, box.top - pad), width: W, height: Math.ceil(box.bottom - box.top + 2 * pad) };
  await page.screenshot({ path: `${out}/${file}`, clip });
  meta.shots.push({ file, label, clip, pixels: [clip.width * DSF, clip.height * DSF], print_width_in: 3.5, dpi_at_3_5_in: Math.round((clip.width * DSF) / 3.5) });
}

// 1-2: an in-scope request answered by a clarification menu, then the narrowing follow-up (same chat)
let page = await newPage();
await ask(page, "book a flight to boston");
await shotLastExchange(page, "ui_clarify.png", "clarify: 'book a flight to boston'");
await ask(page, "i want to book a flight");
await shotLastExchange(page, "ui_narrow.png", "clarify, narrowed: 'i want to book a flight'");
await page.context().close();

// 3-4: an out-of-scope request that is escalated, and the verification dialog of that response
page = await newPage(W, 1400);
await ask(page, "schedule an appointment with the credit counselor for tuesday");
await shotLastExchange(page, "ui_escalate.png", "escalate: 'schedule an appointment with the credit counselor for tuesday'");
await page.locator("button").filter({ hasText: BADGE }).last().click();
await page.waitForTimeout(1500);
const dlg = page.locator("[role=dialog]").first();
await dlg.screenshot({ path: `${out}/ui_verify.png` });
const db = await dlg.boundingBox();
meta.shots.push({ file: "ui_verify.png", label: "verification dialog of the escalated response", clip: db, pixels: [Math.round(db.width * DSF), Math.round(db.height * DSF)] });
await page.context().close();

// 5: the failure mode the set rule does not catch: an out-of-scope question answered with one (wrong) intent
page = await newPage();
await ask(page, "what are black holes");
await shotLastExchange(page, "ui_wrong_answer.png", "answer (wrong, out of scope): 'what are black holes'");
await page.context().close();

// 6: desktop overview of the same product (1280 x 800 CSS px at device scale 2) with the clarification exchange
page = await newPage(1280, 800, 2);
await ask(page, "book a flight to boston");
await page.screenshot({ path: `${out}/ui_desktop.png` });
meta.shots.push({ file: "ui_desktop.png", label: "desktop layout", pixels: [2560, 1600] });
await page.context().close();

await browser.close();
writeFileSync(`${out}/capture.json`, JSON.stringify(meta, null, 1));
console.log(JSON.stringify(meta, null, 1));
