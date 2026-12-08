"use client";

import { useEffect, useState } from "react";
import { verifyMessage } from "@/lib/ccr/client";
import type { VerifyResult } from "@/lib/ccr/verify";
import type { ChatMessage } from "@/lib/chat/types";

export function useVerification(message: ChatMessage, enabled: boolean): VerifyResult | null {
  const [result, setResult] = useState<VerifyResult | null>(null);
  const ccr = message.ccr;
  const content = message.content;
  const query = message.query;
  useEffect(() => {
    if (!enabled || !ccr) return;
    let cancelled = false;
    verifyMessage({ ...message, ccr, content, query }).then((r) => {
      if (!cancelled) setResult(r);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, ccr, content, query]);
  return result;
}
