import "pretendard/dist/web/variable/pretendardvariable-dynamic-subset.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/ibm-plex-mono/600.css";
import "@fontsource/ibm-plex-mono/700.css";
import "@fontsource/ibm-plex-sans-kr/700.css";
import "./globals.css";
import type { Metadata, Viewport } from "next";
import { connection } from "next/server";
import type { ReactNode } from "react";
import { Footer } from "@/components/Footer";
import { Header } from "@/components/Header";
import { Notices } from "@/components/Notices";
import { SessionProvider } from "@/components/SessionProvider";

export const metadata: Metadata = {
  title: { default: "Tieout, 공시 금액 검증", template: "%s | Tieout" },
  description: "재무제표, 주석, 감사보고서, XBRL의 금액이 서로 맞는지 확인합니다.",
};

export const viewport: Viewport = { themeColor: "#0B1620" };

export default async function Layout({ children }: { children: ReactNode }) {
  // 요청마다 새 nonce(proxy.ts)를 붙이려면 미리 만들어 둔 화면을 쓸 수 없다.
  await connection();
  return (
    <html lang="ko">
      <body>
        <SessionProvider>
          <Header />
          <Notices />
          {children}
          <Footer />
        </SessionProvider>
      </body>
    </html>
  );
}
