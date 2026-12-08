"use client";

import { useState } from "react";
import { Copy, Check } from "lucide-react";
import { DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { exportProof } from "@/lib/ccr/client";
import type { Check as VCheck, VerifyResult } from "@/lib/ccr/verify";
import type { ChatMessage } from "@/lib/chat/types";

const ICON: Record<VCheck["status"], string> = { pass: "✅", warn: "⚠️", fail: "❌", info: "ℹ️" };

function Row({ label, value }: { label: string; value: string | React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 border-b border-hairline py-2 last:border-0">
      <span className="text-[11px] uppercase tracking-[0.12em] text-muted">{label}</span>
      <span className="break-all text-sm text-ink">{value}</span>
    </div>
  );
}

export function ProofModal({ message, result }: { message: ChatMessage; result: VerifyResult | null }) {
  const [copied, setCopied] = useState(false);
  const cert = message.ccr?.certificate;

  const copyProof = async () => {
    const text = await exportProof(message);
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard API can be unavailable (e.g. insecure context) — non-fatal
    }
  };

  return (
    <DialogContent>
      <DialogHeader>
        <DialogTitle>🛡️ Confidential Inference Verification</DialogTitle>
        <DialogDescription>
          Every check below was run in this browser from the signed certificate of this specific response.
        </DialogDescription>
      </DialogHeader>

      {!cert ? (
        <p className="text-sm text-muted">No proof data was returned with this message.</p>
      ) : (
        <div className="space-y-0">
          {(result?.checks ?? []).map((c) => (
            <Row key={c.id} label={`${c.id} · ${c.label}`} value={`${ICON[c.status]} ${c.detail}`} />
          ))}
          {!result && <Row label="Status" value="Running checks…" />}
          <Row label="Binding (hardware user-data)" value={cert.bind} />
          <Row label="Calibration table root" value={cert.root} />
          <Row label="Configuration digest" value={cert.cfg} />
        </div>
      )}

      <div className="mt-4 rounded-md bg-lavender/50 p-3 text-xs leading-relaxed text-muted">
        <strong className="text-ink">What this does and doesn&apos;t prove.</strong> The decision shown for this
        message was recomputed here from the signed scores and the calibration table; the table, the signing key and
        the configuration are committed in the user-data of the AMD SEV-SNP report that Microsoft Azure Attestation
        signed. The calibration set is the whole official CLINC150 validation split, so nothing was selected.
        <br />
        <br />
        These checks run in a script delivered by the service itself, so they show consistency with the evidence it
        presents. They do not prove that the configuration is a trusted release, that the service code matches its
        published source (Azure confidential VMs measure firmware, not the service), or that future traffic is
        exchangeable with the calibration data. For an independent check, export the proof and run the standalone
        verifier (<code>tools/verify</code>), which pins the release digest and fetches the attestation keys itself.
      </div>

      <div className="mt-4 flex gap-2">
        <Button variant="outline" size="sm" onClick={copyProof} disabled={!cert}>
          {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          {copied ? "Copied" : "Copy full proof JSON"}
        </Button>
      </div>
    </DialogContent>
  );
}
