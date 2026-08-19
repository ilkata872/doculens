import type { Metadata } from "next";
import { headers } from "next/headers";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export async function generateMetadata(): Promise<Metadata> {
  const requestHeaders = await headers();
  const host = requestHeaders.get("x-forwarded-host") ?? requestHeaders.get("host") ?? "localhost:3000";
  const protocol = requestHeaders.get("x-forwarded-proto") ?? (host.startsWith("localhost") ? "http" : "https");
  const origin = `${protocol}://${host}`;

  return {
    title: "DocuLens — From PDF to clarity",
    description: "Local-first OCR and structured document summaries.",
    openGraph: {
      title: "DocuLens — From PDF to clarity",
      description: "Local-first OCR and structured document summaries.",
      type: "website",
      images: [{ url: `${origin}/og.png`, width: 1731, height: 909, alt: "DocuLens document intelligence" }],
    },
    twitter: {
      card: "summary_large_image",
      title: "DocuLens — From PDF to clarity",
      description: "Local-first OCR and structured document summaries.",
      images: [`${origin}/og.png`],
    },
  };
}

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className={`${geistSans.variable} ${geistMono.variable}`}>{children}</body>
    </html>
  );
}
