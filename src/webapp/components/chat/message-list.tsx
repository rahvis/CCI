"use client";

import { useEffect, useRef } from "react";
import { MessageBubble } from "@/components/chat/message-bubble";
import { INTENTS, domainName } from "@/lib/ccr/intents";
import type { ChatMessage } from "@/lib/chat/types";

export function MessageList({ messages, streamingId }: { messages: ChatMessage[]; streamingId: string | null }) {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  if (messages.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-muted">
        <p className="text-lg font-medium text-ink">Ask the support assistant</p>
        <p className="max-w-sm text-sm">
          Each request is routed to one of {INTENTS.length} CLINC150 {domainName(INTENTS[0].domain).toLowerCase()} intents by a conformal router inside the AMD SEV-SNP enclave:
          answer, clarify or escalate. The decision is signed there and re-checked in your browser.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4 px-4 py-6 sm:px-8">
      {messages.map((m) => (
        <MessageBubble key={m.id} message={m} streaming={m.id === streamingId} />
      ))}
      <div ref={bottomRef} />
    </div>
  );
}
