"use client";

import { useSession } from "./SessionProvider";

/** 외부 회사의 모델을 쓰는 동안 공시 내용이 어디로 가는지 알린다. */
export function TestNotice({ className = "test-notice" }: { className?: string }) {
  const { session } = useSession();
  const provider = session?.modelProvider;
  if (!provider) return null;
  return (
    <p className={className}>
      <b>테스트 중인 서비스입니다.</b> 코드 검증 결과를 먼저 보여 주며, AI 분석은 한 시간 넘게 걸릴 수 있습니다. AI 분석 수행 시 계정과목 이름과 금액 등 공시 내용이 외부({provider})로 전송되며, 전송된 내용은 제품 개선에
      쓰이거나 사람이 읽을 수 있습니다. 공시 전 파일은 {session.draftAnalysis ? `따로 동의할 때만 ${provider}에 전송합니다.` : `${provider}에 전송하지 않습니다.`}
    </p>
  );
}
