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
import { VisitBeacon } from "@/components/VisitBeacon";
import { SITE } from "@/lib/operator";

export const metadata: Metadata = {
  metadataBase: new URL(SITE),
  title: { default: "Tieout, 공시 금액 검증", template: "%s | Tieout" },
  description:
    "상장사 사업보고서와 분기·반기보고서의 재무제표, 주석, 감사보고서, XBRL 금액이 서로 맞는지 확인하고, 맞지 않는 금액의 위치와 근거를 보여 줍니다.",
  openGraph: { type: "website", siteName: "Tieout", locale: "ko_KR" },
  // 검색 등록의 소유 확인. 지우면 확인이 풀린다.
  verification: {
    google: "KNacNl-oUbKxQX67y3G7JrAPmnwJ-zVhgaVIoZsdM9Y",
    other: { "naver-site-verification": "3608e0a178150a723aa52cad9ed9c3c35fa3894b" },
  },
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
          <VisitBeacon />
        </SessionProvider>
      </body>
    </html>
  );
}
