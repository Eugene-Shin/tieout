import type { ReactNode } from "react";
import type { Provider } from "@/lib/api";

/** 색과 로고와 글은 각 서비스의 로그인 버튼 지침을 따른다. */
const BUTTONS: Record<Provider, { className: string; text: string; logo: ReactNode }> = {
  NAVER: {
    className: "social-naver",
    text: "네이버 로그인",
    logo: (
      <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
        <path fill="#fff" d="M16.273 12.845 7.376 0H0v24h7.726V11.156L16.624 24H24V0h-7.727z" />
      </svg>
    ),
  },
  KAKAO: {
    className: "social-kakao",
    text: "카카오 로그인",
    logo: (
      <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
        <path
          fill="#000"
          d="M9 .6C4.03.6 0 3.713 0 7.552c0 2.388 1.558 4.493 3.932 5.745l-.999 3.648c-.088.322.28.579.563.392l4.377-2.889c.37.036.745.056 1.127.056 4.97 0 9-3.112 9-6.952C18 3.713 13.97.6 9 .6z"
        />
      </svg>
    ),
  },
  GOOGLE: {
    className: "social-google",
    text: "Google 계정으로 로그인",
    logo: (
      <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
        <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
        <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
        <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
        <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
      </svg>
    ),
  },
};

export const PROVIDER_NAMES: Record<Provider, string> = { NAVER: "네이버", KAKAO: "카카오", GOOGLE: "Google" };

export function loginHref(provider: Provider, next: string, connect: boolean): string {
  return `/oauth2/authorization/${provider.toLowerCase()}?next=${encodeURIComponent(next)}${connect ? "&connect" : ""}`;
}

export function SocialButton({ provider, next, connect }: { provider: Provider; next: string; connect: boolean }) {
  const { className, text, logo } = BUTTONS[provider];
  return (
    <a className={`social ${className}`} href={loginHref(provider, next, connect)}>
      {logo}
      {text}
    </a>
  );
}
