// Public, deterministic text normalisation (spec "ccr-text/1"); mirrors CIL/src/ccr/text.py.
// Applied identically to calibration data, test data and live user input.
const TRANS: Record<string, string> = {
  "’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...",
};

export function normalizeText(s: string): string {
  let t = s.normalize("NFKC");
  t = t.replace(/[’‘“”–—…]/g, (c) => TRANS[c]);
  return t.replace(/\s+/g, " ").trim();
}
