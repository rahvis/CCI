import assert from "node:assert/strict";
import { test } from "node:test";
import { buildPrompt, spanLogprob } from "./scorer";

// Tokenisation observed on the confidential VM (Gemma-3-1B-it) for "Intent: current location\nQuery: what's the latest ..."
const tokens = ["<bos>", "Intent", ":", " current", " location", "\n", "Query", ":", " what", "'", "s", " the", " latest"];
const lps = [null, -1, -2, -3, -4, -5, -6, -7, -1.5, -0.5, -0.25, -2, -3];

test("span covers exactly the query tokens", () => {
  const { prompt, spanStart } = buildPrompt("current location", "what's the latest");
  assert.equal(prompt, "Intent: current location\nQuery: what's the latest");
  const r = spanLogprob(tokens, lps, prompt, spanStart);
  assert.equal(r.n, 5);
  assert.equal(r.sum, -1.5 - 0.5 - 0.25 - 2 - 3);
});

test("misaligned tokens are rejected, never silently shifted", () => {
  const { prompt, spanStart } = buildPrompt("current location", "what's the latest");
  assert.throws(() => spanLogprob(tokens.slice(0, -1), lps.slice(0, -1), prompt, spanStart));
  assert.throws(() => spanLogprob(tokens, lps.slice(0, -1), prompt, spanStart));
  assert.throws(() => spanLogprob(tokens, lps, prompt, spanStart + 1));
  const withNull = [...lps];
  withNull[9] = null;
  assert.throws(() => spanLogprob(tokens, withNull, prompt, spanStart));
});

test("generic and intent prompts score the same query tokens", () => {
  const a = buildPrompt("distance", "how far is it");
  const g = buildPrompt("general request", "how far is it");
  assert.equal(a.prompt.slice(a.spanStart), g.prompt.slice(g.spanStart));
});
