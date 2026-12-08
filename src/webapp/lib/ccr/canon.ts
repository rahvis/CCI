// Canonical JSON: sorted keys, no whitespace, integers only. Everything that is hashed or signed in
// this system goes through canon(), so the server, the browser and the standalone verifier always
// agree on the exact bytes. Python equivalent: json.dumps(x, sort_keys=True, separators=(",", ":")).

export function canon(v: unknown): string {
  if (v === null) return "null";
  switch (typeof v) {
    case "boolean":
      return v ? "true" : "false";
    case "number":
      if (!Number.isSafeInteger(v)) throw new Error(`canon: only safe integers are allowed, got ${v}`);
      return String(v);
    case "string":
      return JSON.stringify(v);
    case "object": {
      if (Array.isArray(v)) return "[" + v.map(canon).join(",") + "]";
      const o = v as Record<string, unknown>;
      const keys = Object.keys(o)
        .filter((k) => o[k] !== undefined)
        .sort();
      return "{" + keys.map((k) => JSON.stringify(k) + ":" + canon(o[k])).join(",") + "}";
    }
    default:
      throw new Error(`canon: unsupported type ${typeof v}`);
  }
}

export const utf8 = (s: string): Uint8Array => new TextEncoder().encode(s);
