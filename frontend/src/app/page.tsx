import Link from "next/link";
import StatusPanel from "./StatusPanel";

export default function Home() {
  return (
    <main style={{ maxWidth: 640, margin: "4rem auto", padding: "0 1rem" }}>
      <h1>Central AI Commerce Assistant</h1>
      <p>Phase 1: Project Foundation.</p>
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
