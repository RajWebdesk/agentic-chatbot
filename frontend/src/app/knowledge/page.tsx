import type { Metadata } from "next";
import KnowledgePanel from "./KnowledgePanel";

export const metadata: Metadata = {
  title: "Knowledge base - Central AI Commerce Assistant",
};

export default function KnowledgePage() {
  return (
    <main>
      <KnowledgePanel />
    </main>
  );
}
