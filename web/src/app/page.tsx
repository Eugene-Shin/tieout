import type { Metadata } from "next";
import { AiGuide } from "@/components/AiGuide";
import { HomeForm } from "@/components/HomeForm";
import { SITE } from "@/lib/operator";
import sample from "@/lib/sample.json";

export const metadata: Metadata = { alternates: { canonical: "/" } };

/** 검색 엔진에 알리는 사이트 이름. 앞에 적은 이름을 먼저 본다. */
const WEBSITE = {
  "@context": "https://schema.org",
  "@type": "WebSite",
  name: "Tieout",
  alternateName: ["타이아웃", "Tie out", "tieout.kr"],
  url: `${SITE}/`,
};

export default function Page() {
  const thisYear = Number(new Intl.DateTimeFormat("en", { timeZone: "Asia/Seoul", year: "numeric" }).format(new Date()));
  return (
    <main className="wrap">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(WEBSITE) }} />
      <div className="narrow">
        <div className="intro">
          <h1>공시 금액 검증</h1>
          <p>재무제표, 주석, 감사보고서, XBRL의 금액이 서로 맞는지 확인합니다.</p>
        </div>
        <AiGuide />
        <HomeForm thisYear={thisYear} counts={sample.counts} />
        <p className="fine" style={{ marginTop: 22 }}>
          검증 결과는 회계감사 의견이나 투자 권유가 아닙니다.
        </p>
      </div>
    </main>
  );
}
