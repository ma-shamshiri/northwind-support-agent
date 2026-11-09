import type { Metadata, Viewport } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: "Northwind Fiber Support",
  description: "Chat with Northwind Fiber's support assistant. A demo with fictional data.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      {/* Browser extensions add attributes to <body> before React hydrates (ColorZilla
          adds cz-shortcut-listen), which the dev overlay reports as a hydration
          mismatch. This ignores attribute differences on <body> itself only; its
          children are still checked. */}
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
