export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { getState } from "@/lib/ccr/server/state";

// The calibration table, byte-for-byte the canonical JSON whose SHA-256 is the attested root.
export async function GET() {
  const st = getState();
  if (st.phase !== "ready" || !st.tableText) {
    return Response.json({ error: "calibration not finished", phase: st.phase, done: st.done, total: st.total }, { status: 503 });
  }
  return new Response(st.tableText, {
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store", "X-CCR-Root": st.root ?? "" },
  });
}
