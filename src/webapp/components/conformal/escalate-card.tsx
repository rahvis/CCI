import { AlertTriangle } from "lucide-react";
import { SPEC } from "@/lib/ccr/spec";
import type { VerifyView } from "@/lib/ccr/verify";

/** ESCALATE outcome: every intent has p <= alpha, i.e. the request is atypical for all supported intents. */
export function EscalateCard({ view }: { view: VerifyView }) {
  const best = view.p.length ? Math.max(...view.p) : 0;
  return (
    <div className="mt-2 rounded-md border border-verified-red/30 bg-verified-red-bg p-3">
      <div className="flex items-center gap-2 text-sm font-medium text-verified-red">
        <AlertTriangle className="h-4 w-4" />
        I don&apos;t know — this falls outside my calibrated confidence bound
      </div>
      <p className="mt-1.5 text-sm text-ink">
        No supported intent is consistent with this request at the {Math.round((1 - SPEC.alpha) * 100)}% level.
      </p>
      <div className="mt-2 text-xs text-muted">
        Largest conformal p-value over all {view.p.length} intents: {best.toFixed(3)} (escalate when ≤ {SPEC.alpha}) ·
        Reason: NO_INTENT_FITS. Guarantee: an in-scope request is escalated with probability at most {SPEC.alpha}.
      </div>
    </div>
  );
}
