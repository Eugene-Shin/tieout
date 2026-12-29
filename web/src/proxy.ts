import { type NextRequest, NextResponse } from "next/server";

/** 이 서버가 내보낸 스크립트만 실행되게 요청마다 새 nonce를 붙인다. */
export function proxy(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const dev = process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : "";
  const policy = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    // 앱 연결을 허용하면 그 앱의 주소로 돌아간다. 브라우저는 폼이 옮겨 가는 곳까지 여기서 막는다.
    `form-action 'self'${request.nextUrl.pathname === "/connect" ? " https: http://localhost:* http://127.0.0.1:*" : ""}`,
    "frame-ancestors 'none'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  response.headers.set("Referrer-Policy", "same-origin");
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  return response;
}

export const config = {
  matcher: ["/((?!api/|oauth2/|login/oauth2/|mcp$|\\.well-known/|_next/static|_next/image|icon.svg).*)"],
};
