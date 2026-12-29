"use client";

import { useEffect, useRef, useState } from "react";

/** 공시 전 파일을 AI로 분석하기 전에 무엇이 어디로 가는지 알리고 동의를 받는다. provider는 외부 회사의 이름, replaces는 분석 중인 다른 파일이 있는지. */
export function ConsentDialog({ provider, replaces, onAgree, onClose }: { provider: string | null; replaces: boolean; onAgree: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [agreed, setAgreed] = useState(false);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="dialog consent"
      aria-labelledby="consent-title"
      onClose={onClose}
      onClick={(event) => event.target === dialog.current && dialog.current?.close()}
    >
      <h2 id="consent-title">이 파일을 AI로 분석할까요?</h2>
      <div className="test-notice">
        <b>AI 분석을 시작하면 파일 내용이 {provider ?? "AI 서버"}로 전송됩니다.</b>
        <ul>
          <li>계정과목 이름, 표의 줄과 열 이름, 주석 제목과 표 바로 앞 설명의 일부, 일부 금액을 보냅니다. 파일 자체는 보내지 않지만, 여기에 적힌 회사나 사람의 이름은 포함될 수 있습니다.</li>
          {provider && (
            <>
              <li>전송된 내용은 {provider}의 제품 개선에 쓰이거나 사람이 읽을 수 있습니다.</li>
              <li>전송한 뒤에는 되돌릴 수 없습니다.</li>
              <li>기밀 정보와 개인정보가 든 파일은 보내지 않도록 권고합니다. {provider} 약관도 이런 정보를 보내지 말라고 정하고 있습니다.</li>
            </>
          )}
          <li>화면을 닫아도 분석은 계속됩니다. 질문과 답은 결과를 받거나 로그아웃하면 바로 삭제합니다. 결과를 받지 않으면 분석이 끝나고 1시간 뒤, 끝나지 않아도 24시간 뒤에 삭제합니다.</li>
          {replaces && <li>먼저 시작한 다른 파일의 분석은 중단하고 삭제합니다.</li>}
        </ul>
      </div>
      <label className="agree">
        <input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} />
        <span>{provider ? `이 파일에 기밀 정보와 개인정보가 없으며, ${provider} 전송에 동의합니다.` : "AI 서버로 보내는 데 동의합니다."}</span>
      </label>
      <button
        type="button"
        className="primary"
        disabled={!agreed}
        onClick={() => {
          onAgree();
          dialog.current?.close();
        }}
      >
        동의하고 분석하기
      </button>
      <button type="button" className="button" onClick={() => dialog.current?.close()}>
        코드 검증 결과만 보기
      </button>
    </dialog>
  );
}
