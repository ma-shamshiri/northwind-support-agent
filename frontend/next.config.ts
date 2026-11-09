import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // No X-Powered-By header: it only tells scanners what the server runs.
  poweredByHeader: false,
};

export default nextConfig;
