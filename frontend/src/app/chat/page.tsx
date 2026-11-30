import type { Metadata } from "next";
import ChatWindow from "./ChatWindow";

export const metadata: Metadata = {
  title: "Chat - Central AI Commerce Assistant",
};

export default function ChatPage() {
  return (
    <main>
      <ChatWindow />
    </main>
  );
}
