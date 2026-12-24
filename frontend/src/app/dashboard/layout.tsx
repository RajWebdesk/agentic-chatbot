import type { Metadata } from "next";
import { Suspense, type ReactNode } from "react";
import DashboardHeader from "./DashboardHeader";
import "./dashboard.css";

export const metadata: Metadata = {
  title: "Dashboard - Central AI Commerce Assistant",
};

export default function DashboardLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={null}>
      <div className="dash">
        <DashboardHeader />
        <main className="content">{children}</main>
      </div>
    </Suspense>
  );
}
