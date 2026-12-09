// Mock of the two vLLM endpoints the CCR service uses, for end-to-end tests on any machine (no GPU, no model).
//   node server.mjs [port] [vocab.jsonl]   default port 18000; vocab.jsonl = the bank's calibration file (field "text")
//                                          whose words define the domain vocabulary (default: a small banking list)
// /v1/completions  (echo + logprobs): deterministic pseudo log-probs; a query token that shares a 4-letter stem with a word of
//                  the intent label gets a likelihood bonus, so in-scope requests look typical for their intent and
//                  unrelated requests do not. The token strings reproduce the prompt exactly (like the real tokenizer's alignment).
// /v1/chat/completions (stream): a canned two-sentence reply.
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const port = Number(process.argv[2] || 18000);
const COMMON = new Set("what is the a an of to in on for and or how do i my me you can please are it that this with about tell want need would like could does did be have has will your there from at by as if so not no yes".split(" "));
// stems of the domain's words: every non-generic intent finds a request about the domain more typical than a generic request does
let DOMAIN = new Set("acco bank card mone pay bill tran bala spen rout numb pin orde chec depo free paym cred debi inte rate loan char send tran cash stat ove".split(" "));
if (process.argv[3]) {
  DOMAIN = new Set();
  for (const line of readFileSync(process.argv[3], "utf8").split("\n")) {
    if (!line.trim()) continue;
    for (const w of (JSON.parse(line).text ?? "").toLowerCase().split(/[^a-z]+/)) if (w.length >= 3 && !COMMON.has(w)) DOMAIN.add(w.slice(0, 4));
  }
}
const STOP = new Set(["my", "the", "to", "a", "of", "and", "is", "for", "me", "i", "it", "on", "in", "you"]);

function hashFrac(s) {
  return createHash("sha1").update(s).digest().readUInt16BE(0) / 65535;
}

function tokenize(prompt) {
  const toks = prompt.match(/\n|[ ]*[^\s]+/g) ?? [];
  if (toks.join("") !== prompt) throw new Error("mock tokenizer cannot reproduce the prompt");
  return toks;
}

function score(prompt) {
  const m = prompt.match(/^Intent: ([^\n]*)\nQuery:/);
  const label = m ? m[1] : "";
  const stems = label.toLowerCase().split(/\s+/).filter((w) => w.length >= 4).map((w) => w.slice(0, 4));
  const toks = tokenize(prompt);
  const tokens = ["<bos>", ...toks];
  const queryStart = prompt.indexOf("\nQuery:") + "\nQuery:".length;
  let pos = 0;
  const lps = [null];
  for (const t of toks) {
    let lp = -(2.0 + 3.0 * hashFrac(t.trim().toLowerCase()));
    if (pos >= queryStart && label !== "general request") {
      const w = t.trim().toLowerCase();
      lp += -0.35 + 1.2 * (hashFrac(label + "|" + t) - 0.5);                    // an unrelated intent explains the query slightly worse than the generic prompt
      const known = COMMON.has(w) || (w.length >= 3 && DOMAIN.has(w.slice(0, 4))) || (w.length >= 4 && stems.includes(w.slice(0, 4)));
      if (!known && /[a-z]/.test(w)) lp -= 0.8;                                       // content words nobody expects: every intent explains them worse
      if (w.length >= 3 && DOMAIN.has(w.slice(0, 4)) && !STOP.has(w)) lp += 1.1;       // banking vocabulary is typical for every banking intent
      if (w.length >= 4 && stems.includes(w.slice(0, 4)) && !STOP.has(w)) lp += 2.2;   // a related intent explains matching words much better
    }
    pos += t.length;
    lps.push(lp);
  }
  let off = 0;
  const textOffset = [0];
  for (const t of toks) {
    textOffset.push(off);
    off += t.length;
  }
  return { tokens, token_logprobs: lps, text_offset: textOffset.slice(0, tokens.length) };
}

const server = createServer((req, res) => {
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    try {
      if (req.method === "GET" && req.url === "/v1/models") {
        res.setHeader("Content-Type", "application/json");
        return res.end(JSON.stringify({ object: "list", data: [{ id: "gemma-1b" }] }));
      }
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) : {};
      if (req.url === "/v1/completions") {
        const prompts = Array.isArray(body.prompt) ? body.prompt : [body.prompt];
        res.setHeader("Content-Type", "application/json");
        return res.end(JSON.stringify({ choices: prompts.map((p, index) => ({ index, text: "", logprobs: score(p) })) }));
      }
      if (req.url === "/v1/chat/completions") {
        res.writeHead(200, { "Content-Type": "text/event-stream" });
        const words = "Sure. I will take care of that request for you now.".split(" ");
        words.forEach((w, i) => res.write(`data: ${JSON.stringify({ choices: [{ delta: { content: (i ? " " : "") + w } }] })}\n\n`));
        res.write("data: [DONE]\n\n");
        return res.end();
      }
      res.statusCode = 404;
      res.end("not found");
    } catch (e) {
      res.statusCode = 500;
      res.end(String(e));
    }
  });
});
server.listen(port, "127.0.0.1", () => console.log(`mock vLLM on http://127.0.0.1:${port}`));
