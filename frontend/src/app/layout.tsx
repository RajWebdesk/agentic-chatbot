import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Central AI Commerce Assistant",
  description: "Dashboard for the central AI commerce assistant platform",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
