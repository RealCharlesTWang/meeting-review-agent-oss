import type { NextConfig } from "next";

const backendUrl = (process.env.WEB_BACKEND_URL ?? "http://127.0.0.1:8002").replace(/\/+$/, "");

const config: NextConfig = {
  devIndicators: false,
  outputFileTracingRoot: __dirname,
  turbopack: { root: __dirname },
  async rewrites() {
    return [{ source: "/backend/:path*", destination: `${backendUrl}/:path*` }];
  },
};

export default config;
