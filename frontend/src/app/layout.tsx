import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";

import "./globals.css";

// Self-hosted (decision 50): no request to a font service. Inter, SIL OFL 1.1
// (fonts/OFL.txt), the Latin variable-weight file.
const inter = localFont({
  src: "./fonts/inter-latin-wght-normal.woff2",
  variable: "--font-inter",
  weight: "100 900",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Northwind Fiber Support",
  description: "Chat with Northwind Fiber's support assistant. A demo with fictional data.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#ffffff",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={inter.variable}>
      {/* Browser extensions add attributes to <body> before React hydrates (ColorZilla
          adds cz-shortcut-listen), which the dev overlay reports as a hydration
          mismatch. This ignores attribute differences on <body> itself only; its
          children are still checked. */}
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
