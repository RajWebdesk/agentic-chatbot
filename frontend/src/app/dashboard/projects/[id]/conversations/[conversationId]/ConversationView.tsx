"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import type { ConversationDetail } from "../../../../../../lib/dashboardApi";
import { useDashboardApi } from "../../../../../../lib/useDashboardApi";
import VisitorLabel from "../VisitorLabel";
import CustomerFile from "./CustomerFile";
import RichText from "../../../../../chat/RichText";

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
    <div className="stack">
      <div>
        <p>
          <Link href={`/dashboard/projects/${id}/conversations`}>← All conversations</Link>
        </p>
        <h1>Conversation</h1>
        {conversation && (
          <>
            <VisitorLabel visitor={conversation} />
            <small>Started {new Date(conversation.created_at).toLocaleString()}</small>
          </>
        )}
      </div>
      {problem && <p role="alert">{problem}</p>}
      {!conversation && !problem && <p className="muted">Loading…</p>}
      {conversation && (
        <div className="card">
          <div className="chat">
            {conversation.messages.map((message) => (
              <div key={message.id} className={message.role === "user" ? "bubble bubble-user" : "bubble"}>
                <strong>{message.role === "user" ? "Customer" : "Assistant"}</strong>
                <div>{message.role === "assistant" ? <RichText text={message.content} /> : message.content}</div>
                {(conversation.attachments ?? [])
                  .filter((file) => file.message_id === message.id)
                  .map((file) => (
                    <CustomerFile key={file.id} projectId={id} file={file} />
                  ))}
                {message.tools.length > 0 && (
                  <small>
                    Tools used:{" "}
                    {message.tools.map((tool) => `${tool.tool_name}${tool.ok ? "" : ` (failed: ${tool.error_code ?? "error"})`} ${tool.duration_ms} ms`).join(", ")}
                  </small>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
