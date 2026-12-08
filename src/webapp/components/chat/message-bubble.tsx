"use client";

import { HipaaEnclaveBadge } from "@/components/confidential/hipaa-enclave-badge";
import { ClinicalConfidence } from "@/components/conformal/clinical-confidence";
import { DifferentialSet } from "@/components/conformal/differential-set";
import { EscalateCard } from "@/components/conformal/escalate-card";
import { INTENTS } from "@/lib/ccr/intents";
import { useVerification } from "@/lib/ccr/use-verification";
import type { ChatMessage } from "@/lib/chat/types";

export function MessageBubble({ message, streaming }: { message: ChatMessage; streaming?: boolean }) {
  const isUser = message.role === "user";
  // Hooks run before any early return. Cards and badge come from the locally RECOMPUTED view of the
  // signed certificate, never from a server-computed flag.
  const result = useVerification(message, !isUser && !streaming);

  if (isUser) {
    return (
      <div className="flex justify-end">
        <div className="max-w-[75%] rounded-lg bg-ink px-4 py-2.5 text-[15px] text-paper shadow-softer">
          {message.content}
        </div>
      </div>
    );
  }

  if (message.error) {
    return (
      <div className="flex justify-start">
        <div className="max-w-[75%] rounded-lg border border-verified-red/30 bg-verified-red-bg px-4 py-2.5 text-[15px] text-verified-red">
          {message.error}
        </div>
      </div>
    );
  }

  const view = result?.view ?? null;

  return (
    <div className="flex justify-start">
      <div className="max-w-[80%]">
        <div className="rounded-lg border border-hairline bg-paper-cool px-4 py-2.5 text-[15px] text-ink shadow-softer">
          {message.content ||
            (streaming ? <span className="text-sm text-muted">Scoring {INTENTS.length} intents inside the enclave…</span> : null)}
          {streaming && message.content && (
            <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-teal/60 align-middle" />
          )}
        </div>

        {view &&
          (view.decision === "escalate" ? (
            <EscalateCard view={view} />
          ) : view.decision === "clarify" ? (
            <DifferentialSet view={view} />
          ) : (
            <ClinicalConfidence view={view} />
          ))}

        {message.ccr && !streaming && <HipaaEnclaveBadge message={message} result={result} />}
      </div>
    </div>
  );
}
