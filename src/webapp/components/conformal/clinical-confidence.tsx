import { SPEC } from "@/lib/ccr/spec";
import { INTENTS, domainName, intentName } from "@/lib/ccr/intents";
import type { VerifyView } from "@/lib/ccr/verify";

/** ANSWER outcome: exactly one intent stays in the conformal set. Everything shown is recomputed locally. */
export function ClinicalConfidence({ view }: { view: VerifyView }) {
  const p = view.p[view.intent] ?? 0;
  const pct = Math.round(p * 1000) / 10;
  const it = INTENTS[view.intent];
  return (
    <div className="mt-2 rounded-md border border-hairline bg-mint/40 p-3">
      <div className="flex items-center justify-between text-[11px] uppercase tracking-[0.12em] text-muted">
        <span>Conformal routing · {Math.round((1 - SPEC.alpha) * 100)}% target coverage · answer</span>
      </div>
      <div className="mt-1.5 text-sm text-ink">
        Routed to <span className="font-medium">{intentName(view.intent)}</span>{" "}
        <span className="text-muted">· {domainName(it.domain)}</span>
      </div>
      <div className="mt-1.5 flex items-center gap-2">
        <div className="h-2 flex-1 overflow-hidden rounded-full bg-hairline/60">
          <div
            className="h-full rounded-full bg-teal transition-[width]"
            style={{ width: `${Math.max(2, Math.min(100, pct))}%` }}
          />
        </div>
        <span className="text-sm font-medium text-ink">{p.toFixed(2)}</span>
      </div>
      <div className="mt-1 text-xs text-muted">
        Credibility = conformal p-value of this intent (rank among its calibration queries). It is not a probability.
        No other intent stays in the {Math.round((1 - SPEC.alpha) * 100)}% set.
      </div>
    </div>
  );
}
