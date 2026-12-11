"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import type { ConversationDetail } from "../../../../../../lib/dashboardApi";
import { useDashboardApi } from "../../../../../../lib/useDashboardApi";

// One conversation, as the customer and the assistant saw it, with which tools the assistant used (plan task 7.8).
export default function ConversationView() {
  const { id, conversationId } = useParams<{ id: string; conversationId: string }>();
  const api = useDashboardApi();
  const [conversation, setConversation] = useState<ConversationDetail | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<ConversationDetail>(`/api/projects/${id}/conversations/${conversationId}`)
      .then((value) => !cancelled && setConversation(value))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, id, conversationId]);

  return (
    <>
      <p>
        <Link href={`/dashboard/projects/${id}/conversations`}>← All conversations</Link>
      </p>
      {problem && <p role="alert">{problem}</p>}
      {!conversation && !problem && <p>Loading…</p>}
      {conversation && (
        <>
          <h1>Conversation</h1>
          <p>
            <small>Started {new Date(conversation.created_at).toLocaleString()}</small>
          </p>
          {conversation.messages.map((message) => (
            <div
              key={message.id}
              style={{
                margin: "0.5rem 0",
                padding: "0.5rem 0.75rem",
                borderRadius: 8,
                background: message.role === "user" ? "#eef3ff" : "#f4f4f4",
                maxWidth: "40rem",
                whiteSpace: "pre-wrap",
              }}
            >
              <strong>{message.role === "user" ? "Customer" : "Assistant"}</strong>
              <div>{message.content}</div>
              {message.tools.length > 0 && (
                <small>
                  Tools used:{" "}
                  {message.tools.map((tool) => `${tool.tool_name}${tool.ok ? "" : ` (failed: ${tool.error_code ?? "error"})`} ${tool.duration_ms} ms`).join(", ")}
                </small>
              )}
            </div>
          ))}
        </>
      )}
    </>
  );
}
