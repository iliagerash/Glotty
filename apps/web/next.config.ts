import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The shared API client is TypeScript source, compiled with the app.
  transpilePackages: ["@glotty/api"],
};

export default nextConfig;
