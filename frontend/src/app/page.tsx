import Link from "next/link";
import StatusPanel from "./StatusPanel";

export default function Home() {
  return (
    <main style={{ maxWidth: 640, margin: "4rem auto", padding: "0 1rem" }}>
      <h1>Central AI Commerce Assistant</h1>
      <p>A shopping and support assistant for your online store. Sign in to set up your shop.</p>
      <StatusPanel />
      <p>
        <Link href="/chat">Open the chat</Link>
      </p>
      <p>
        <Link href="/dashboard">Open the dashboard (sign-in required)</Link>
      </p>
    </main>
  );
}
