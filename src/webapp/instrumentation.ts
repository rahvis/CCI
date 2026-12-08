// Next.js 15's stable instrumentation hook: register() runs once when the server process starts.
// It starts the boot-time calibration ceremony in the background (it takes minutes on a CPU-only VM),
// so the UI is served immediately and shows the calibration progress. See lib/ccr/server/state.ts.
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { initCcr } = await import("./lib/ccr/server/state");
    void initCcr();
  }
}
