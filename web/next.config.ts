import type { NextConfig } from "next";

// 배포할 때는 앞의 프록시(Caddyfile)가 나누고, 개발할 때는 여기서 API로 넘긴다.
const api = process.env.TIEOUT_API_URL;

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    if (!api) return [];
    return ["/api/:path*", "/oauth2/:path*", "/login/oauth2/:path*", "/mcp", "/.well-known/:path*"].map((source) => ({
      source,
      destination: api + source,
    }));
  },
};

export default config;
