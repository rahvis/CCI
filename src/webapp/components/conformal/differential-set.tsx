import { Check } from "lucide-react";
import { SPEC } from "@/lib/ccr/spec";
import { menuView } from "@/lib/ccr/core";
import { INTENTS, domainName, intentName } from "@/lib/ccr/intents";
import type { VerifyView } from "@/lib/ccr/verify";

/** CLARIFY outcome: several intents cannot be ruled out. The set contains the true intent with probability >= 1 - alpha. */
export function DifferentialSet({ view }: { view: VerifyView }) {
  const menu = menuView(view.set, view.p.map((x) => ({ num: x, den: 1 })));
  const pct = Math.round((1 - SPEC.alpha) * 100);
  return (
    <div className="mt-2 rounded-md border border-hairline bg-peach/40 p-3">
      <div className="text-[11px] uppercase tracking-[0.12em] text-muted">
        Conformal set C(x) · coverage {pct}% · {view.set.length} intents
      </div>
      <ul className="mt-2 space-y-1.5">
        {menu.items.map((i) => (
          <li key={i} className="flex items-center justify-between rounded-sm bg-paper px-2 py-1 text-sm text-ink">
            <span className="flex items-center gap-2">
              <Check className="h-3.5 w-3.5 text-verified-green" />
              {intentName(i)} <span className="text-xs text-muted">· {domainName(INTENTS[i].domain)}</span>
            </span>
            <span className="font-mono text-xs">p={view.p[i].toFixed(2)}</span>
          </li>
        ))}
      </ul>
      <div className="mt-2 text-xs text-muted">
        {menu.more > 0 ? `Showing the ${menu.items.length} most plausible; ${menu.more} more stay in the set. ` : ""}
        Every intent in the set has a conformal p-value above {SPEC.alpha}; the true intent is among them with probability at
        least {pct}%.
      </div>
    </div>
  );
}
