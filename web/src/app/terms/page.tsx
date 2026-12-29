import type { Metadata } from "next";
import { TestNotice } from "@/components/TestNotice";

export const metadata: Metadata = { title: "이용약관" };

export default function Page() {
  return (
    <main className="wrap page">
      <div className="narrow terms">
        <h1 className="page-title">이용약관</h1>
        <h2 className="setting-title">서비스</h2>
        <p>Tieout은 상장사 공시의 금액이 서로 맞는지 비교해 보여 줍니다. 검증 결과는 회계감사 의견이나 투자 권유가 아니며, 틀린 지적이 있을 수 있습니다.</p>
        <h2 className="setting-title">이용 대상</h2>
        <p>만 18세 이상이 이용할 수 있습니다.</p>
        <h2 className="setting-title">로그인</h2>
        <p>로그인 서비스가 주는 이용자 식별자만 받습니다. 이름과 이메일은 받지 않습니다. 계정을 삭제하면 검증 목록도 삭제됩니다.</p>
        <h2 className="setting-title">AI 분석</h2>
        <p>공개된 공시만 AI로 분석합니다. 공시 전 파일은 AI에 보내지 않습니다.</p>
        <TestNotice />
        <h2 className="setting-title">공시 전 파일</h2>
        <p>올린 파일은 검증이 끝나면 바로 삭제하고 저장하지 않습니다.</p>
      </div>
    </main>
  );
}
