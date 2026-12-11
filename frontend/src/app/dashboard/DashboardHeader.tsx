"use client";

import { UserButton } from "@clerk/nextjs";
import Link from "next/link";
import ProjectSwitcher from "./ProjectSwitcher";

export default function DashboardHeader() {
  return (
    <header
      style={{
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        gap: "1rem",
        padding: "0.75rem 1.5rem",
        borderBottom: "1px solid #ddd",
      }}
    >
      <nav style={{ display: "flex", gap: "1rem", alignItems: "center" }}>
        <strong>Central AI Commerce Assistant</strong>
        <Link href="/dashboard">Projects</Link>
      </nav>
      <div style={{ display: "flex", gap: "1rem", alignItems: "center" }}>
        <ProjectSwitcher />
        <UserButton />
      </div>
    </header>
  );
}
