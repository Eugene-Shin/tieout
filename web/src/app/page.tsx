import type { Metadata } from "next";
import { AiGuide } from "@/components/AiGuide";
import { HomeForm } from "@/components/HomeForm";
import sample from "@/lib/sample.json";

export const metadata: Metadata = { alternates: { canonical: "/" } };

export default function Page() {
  const thisYear = Number(new Intl.DateTimeFormat("en", { timeZone: "Asia/Seoul", year: "numeric" }).format(new Date()));
  return (
    <main className="wrap">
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
