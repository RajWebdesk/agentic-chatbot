import type { Metadata } from "next";
import { Suspense, type ReactNode } from "react";
import { ClerkShell } from "../ClerkShell";
import DashboardHeader from "./DashboardHeader";

export const metadata: Metadata = {
  title: "Dashboard - Central AI Commerce Assistant",
};

export default function DashboardLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={null}>
      <ClerkShell>
        <DashboardHeader />
        <main style={{ padding: "1rem 1.5rem" }}>{children}</main>
      </ClerkShell>
    </Suspense>
  );
}
