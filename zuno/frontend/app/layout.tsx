import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Zuno",
  description: "A search engine built from scratch: crawler, inverted index, BM25F.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
