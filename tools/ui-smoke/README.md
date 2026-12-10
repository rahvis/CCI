# UI smoke test

```bash
npm i && npx playwright install chromium
node ui-smoke.mjs https://20.127.95.200 ui-smoke-out "book a flight to boston|what is the capital of mongolia"
```
Writes screenshots (`00-start.png`, `01-result.png`, ..., `modal.png`) and `report.json` (badge and card per query, the proof modal text,
console errors). Exit code 1 if the page logged an error. Needs the service to have finished its calibration ceremony.

Behind the access gate (`src/tls-proxy/server.js`) both scripts log in with the password in the environment variable `CCR_DEMO_PASSWORD`; the password is not in this repository.
`paper-screenshots.mjs` takes the screenshots of the chat UI for the paper's appendix from the live service (`node paper-screenshots.mjs URL OUT_DIR [CSS_WIDTH]`).
