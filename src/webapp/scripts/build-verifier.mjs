// Builds the standalone verifier: a single hash-pinned Node file and a single offline HTML file.
import { build } from "esbuild";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const tool = path.resolve(here, "../../../tools/verify");
const dist = path.join(tool, "dist");
mkdirSync(dist, { recursive: true });
const common = { bundle: true, minify: false, legalComments: "none", target: "es2022", absWorkingDir: path.resolve(here, "..") };

await build({ ...common, entryPoints: [path.join(tool, "src/cli.ts")], outfile: path.join(dist, "ccr-verify.mjs"), platform: "node", format: "esm",
  banner: { js: "#!/usr/bin/env node\nimport { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" } });

const page = await build({ ...common, entryPoints: [path.join(tool, "src/page.ts")], write: false, platform: "browser", format: "iife" });
const html = readFileSync(path.join(tool, "src/page.html"), "utf8").replace("/*__BUNDLE__*/", () => page.outputFiles[0].text.replace(/<\/script/gi, "<\\/script"));
writeFileSync(path.join(dist, "ccr-verify.html"), html);

const sums = ["ccr-verify.mjs", "ccr-verify.html"].map((f) => `${createHash("sha256").update(readFileSync(path.join(dist, f))).digest("hex")}  ${f}`);
writeFileSync(path.join(dist, "SHA256SUMS"), sums.join("\n") + "\n");
console.log(sums.join("\n"));
