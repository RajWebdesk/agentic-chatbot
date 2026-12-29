import type { Metadata } from "next";
import Link from "next/link";
import "./dashboard/dashboard.css";

export const metadata: Metadata = {
  title: "askbott - shopping and support assistant for online stores",
  description: "A chat assistant for your online store that answers from your documents and finds your products.",
};

const FEATURES = [
  {
    title: "Answers from your documents",
    text: "Upload your shipping, returns and product guides. The assistant answers from them.",
  },
  {
    title: "Finds your products",
    text: "Connect Shopify or BigCommerce, and shoppers get prices and availability from your own store.",
  },
  {
    title: "Passes on to your team",
    text: "When a shopper needs a person, their request appears in your dashboard.",
  },
];

export default function Home() {
  return (
    <div className="dash home">
      <main className="home-main">
        <header className="home-hero">
          <h1>askbott</h1>
          <p>A shopping and support assistant for your online store.</p>
          <Link href="/dashboard" className="home-cta">
            Sign in
          </Link>
          <p className="muted">For store owners and their teams.</p>
        </header>
        <ul className="home-features">
          {FEATURES.map((feature) => (
            <li key={feature.title}>
              <h2>{feature.title}</h2>
              <p className="muted">{feature.text}</p>
            </li>
          ))}
        </ul>
      </main>
    </div>
  );
}
