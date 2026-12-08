"use client";

import { ShieldCheck, ShieldAlert, ShieldOff } from "lucide-react";
import { Dialog, DialogTrigger } from "@/components/ui/dialog";
import { ProofModal } from "@/components/confidential/proof-modal";
import type { VerifyResult } from "@/lib/ccr/verify";
import type { ChatMessage } from "@/lib/chat/types";

const TONE = {
  green: {
    Icon: ShieldCheck,
    classes: "bg-verified-green-bg text-verified-green",
    label: "AMD SEV-SNP | Enclave Verified",
    title: "All checks passed in this page. For an independent check, export the proof and run the standalone verifier.",
  },
  yellow: {
    Icon: ShieldAlert,
    classes: "bg-verified-yellow-bg text-verified-yellow",
    label: "Unverified Host / Standard Compute",
    title: "Some checks could not be completed. Open for details.",
  },
  red: {
    Icon: ShieldOff,
    classes: "bg-verified-red-bg text-verified-red",
    label: "Verification Failed",
    title: "A check failed: do not trust this response.",
  },
} as const;

export function HipaaEnclaveBadge({ message, result }: { message: ChatMessage; result: VerifyResult | null }) {
  // Never green until the checks have actually run in this browser.
  const tone = result ? TONE[result.state] : { ...TONE.yellow, label: "Verifying…", title: "Checking the certificate…" };
  const Icon = tone.Icon;
  return (
    <Dialog>
      <DialogTrigger asChild>
        <button
          type="button"
          title={tone.title}
          className={`mt-1.5 inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-opacity hover:opacity-80 ${tone.classes}`}
        >
          <Icon className="h-3.5 w-3.5" />
          {tone.label}
        </button>
      </DialogTrigger>
      <ProofModal message={message} result={result} />
    </Dialog>
  );
}
