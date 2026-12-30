"use client";

import { useEffect, useRef, useState } from "react";

// 문구를 바꾸면 버전(lib/operator.ts, Consents.java)과 개인정보 처리방침도 함께 바꾼다.
const TRANSFER = [
  ["전송 항목", "항목 이름, 표의 줄과 열 이름, 구역 이름, 주석 제목, 표 바로 앞의 설명 일부(120자까지), 일부 표의 금액. 그 안에 적힌 회사나 사람의 이름과 사건 설명"],
  ["받는 곳", "Google LLC. 국내대리인 구글코리아 유한회사 02-722-7778, data-access-requests@google.com"],
  ["나라, 시기, 방법", "미국 등 Google이 시설을 운영하는 나라. 분석하는 동안 암호화된 통신으로 전송"],
  ["받는 곳의 이용 목적", "AI 분석 결과 제공, Google의 제품과 기술 개선, 부정 이용 확인"],
  ["받는 곳의 보유 기간", "Google의 약관과 정책에 따름. 무료 API로 받은 내용의 보유 기간은 약관에 나와 있지 않음"],
  ["거부하는 방법과 효과", "동의하지 않고 “취소”를 누르면 됩니다. AI 분석만 할 수 없고, 코드 검증은 그대로 이용할 수 있습니다."],
];

/** 공시 전 파일을 AI로 분석하기 전에 무엇이 어디로 가는지 알리고 동의를 받는다. isExternal은 외부 회사(Google)로 보내는지, replaces는 분석 중인 다른 파일이 있는지. */
export function ConsentDialog({ isExternal, replaces, onAgree, onClose }: { isExternal: boolean; replaces: boolean; onAgree: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [confirmed, setConfirmed] = useState(false);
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
        <b>AI 분석을 시작하면 파일 내용의 일부가 {isExternal ? "Google로" : "AI 서버로"} 전송됩니다.</b>
        <ul>
          {isExternal && (
            <>
              <li>전송된 내용은 Google의 제품 개선에 쓰이거나 사람이 읽을 수 있으며, 전송한 뒤에는 되돌릴 수 없습니다.</li>
              <li>
                <b>기밀 정보, 미공개 중요정보, 개인정보가 든 파일은 AI로 분석하지 않도록 권고합니다.</b>
              </li>
            </>
          )}
          {isExternal && <li>AI 분석은 한 시간 넘게 걸릴 수 있습니다.</li>}
          <li>
            화면을 닫아도 분석은 계속됩니다. 질문과 답은 결과를 받거나 로그아웃하면 바로 삭제합니다. 결과를 받지 않으면 분석이 끝나고 1시간 뒤, 끝나지
            않아도 24시간 뒤에 삭제합니다.
          </li>
          {replaces && <li>먼저 시작한 다른 파일의 분석은 중단하고 삭제합니다.</li>}
        </ul>
      </div>
      {isExternal && (
        <>
          <div className="legal-table">
            <table>
              <tbody>
                {TRANSFER.map(([name, content]) => (
                  <tr key={name}>
                    <th scope="row">{name}</th>
                    <td>{content}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <label className="agree">
            <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
            <span>(필수) 이 파일에 기밀 정보와 개인정보가 없음을 확인했습니다.</span>
          </label>
        </>
      )}
      <label className="agree">
        <input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} />
        <span>
          {isExternal
            ? "(선택) 위 내용대로 Google에 제공하고 국외로 전송하는 데 동의합니다. 동의해야 AI 분석을 시작할 수 있습니다."
            : "AI 서버로 보내는 데 동의합니다."}
        </span>
      </label>
      <button
        type="button"
        className="primary"
        disabled={!agreed || (isExternal && !confirmed)}
        onClick={() => {
          onAgree();
          dialog.current?.close();
        }}
      >
        동의하고 분석하기
      </button>
      <button type="button" className="button" onClick={() => dialog.current?.close()}>
        취소
      </button>
    </dialog>
  );
}
