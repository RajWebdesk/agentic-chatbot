"use client";

import { UserButton } from "@clerk/nextjs";
import Link from "next/link";
import ProjectSwitcher from "./ProjectSwitcher";

export default function DashboardHeader() {
  return (
    <header className="topbar">
      <nav className="topbar-group">
        <Link href="/dashboard" className="brand">
          <span className="brand-mark" aria-hidden="true">
            AI
          </span>
          Central AI Commerce Assistant
        </Link>
        <Link href="/dashboard">Projects</Link>
      </nav>
      <div className="topbar-group">
        <ProjectSwitcher />
        <UserButton />
      </div>
    </header>
  );
}
