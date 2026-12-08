"use client";

import { useEffect, useState } from "react";

interface AttestationStatus {
  phase: string;
  calibration?: { done: number; total: number };
  verified: boolean;
  enclave_pubkey: string;
  is_local_dev_placeholder: boolean;
}

export function FooterStatusPill() {
  const [status, setStatus] = useState<AttestationStatus | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      let next = 60_000;
      try {
        const resp = await fetch("/api/attestation", { cache: "no-store" });
        const data = await resp.json();
        if (!cancelled) setStatus(data);
        if (data.phase !== "ready") next = 5_000;
      } catch {
        if (!cancelled) setStatus(null);
      }
      if (!cancelled) timer = setTimeout(poll, next);
    };
    poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, []);

  if (!status) return <span className="text-xs text-muted">Checking enclave session…</span>;

  if (status.phase === "calibrating" || status.phase === "starting") {
    const c = status.calibration;
    return (
      <span className="text-xs text-verified-yellow">
        🟡 Calibrating the router inside the enclave{c && c.total ? ` · ${c.done}/${c.total} calibration queries` : "…"}
      </span>
    );
  }
  if (status.phase === "attesting") return <span className="text-xs text-verified-yellow">🟡 Requesting attestation…</span>;
  if (status.phase === "error") return <span className="text-xs text-verified-red">🔴 Router unavailable</span>;

  const keyPrefix = status.enclave_pubkey ? status.enclave_pubkey.slice(2, 10) : "————————";
  if (status.verified) {
    return (
      <span className="text-xs text-verified-green">🟢 MAA Session Active | Enclave Key Bound: 0x{keyPrefix}…</span>
    );
  }
  if (status.is_local_dev_placeholder) {
    return <span className="text-xs text-verified-yellow">🟡 Local dev — no real attestation available</span>;
  }
  return <span className="text-xs text-verified-red">🔴 MAA Session Unverified</span>;
}
