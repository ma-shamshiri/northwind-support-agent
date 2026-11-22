import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // No X-Powered-By header: it only tells scanners what the server runs.
  poweredByHeader: false,
  // `next dev` would otherwise write an AGENTS.md for AI coding agents (on by default
  // since Next.js 16.3); the project's own instructions live in CLAUDE.md.
  agentRules: false,
  // `next build` also writes a self-contained server (.next/standalone) with only the
  // files it needs, so the container image carries no package manager or full
  // node_modules (frontend/Dockerfile). `next start` and Vercel are unaffected.
  output: "standalone",
};

export default nextConfig;
