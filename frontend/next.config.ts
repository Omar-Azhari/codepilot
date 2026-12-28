import type { NextConfig } from "next";

// The browser only ever talks to this origin. /api/* is proxied to the FastAPI backend,
// so the session cookie stays first-party and no API origin or token reaches the client.
const apiOrigin = process.env.CODEPILOT_API_ORIGIN ?? "http://127.0.0.1:8040";

const csp = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline'" + (process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : ""),
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self'",
  "connect-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  // The dev stack is served on 127.0.0.1 so it cannot collide with other local projects on localhost.
  allowedDevOrigins: ["127.0.0.1"],
  devIndicators: false,
  turbopack: { root: __dirname },
  // Keep generated files out of the source tree.
  agentRules: false,
  experimental: { agentUpgrade: false },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiOrigin}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
};

export default config;
