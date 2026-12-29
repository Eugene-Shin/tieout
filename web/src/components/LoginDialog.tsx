"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { TestNotice } from "./TestNotice";

/** isFile은 공시 전 파일의 결과에서 열었는지. 그 결과는 저장하지 않아 로그인하러 가면 사라진다. */
export function LoginDialog({ isFile, onLogin, onClose }: { isFile: boolean; onLogin: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const router = useRouter();
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby="login-title"
      onClose={onClose}
      onClick={(event) => event.target === dialog.current && dialog.current?.close()}
    >
      <h2 id="login-title">로그인이 필요합니다</h2>
      <p>
        AI 분석은 로그인 후 이용할 수 있습니다.{" "}
        {isFile ? "로그인하러 가면 이 결과가 사라지므로, 로그인한 뒤 파일을 다시 올려 주세요." : "분석 결과는 검증 목록에 저장됩니다."}
      </p>
      {!isFile && <TestNotice />}
      <button
        type="button"
        className="primary"
        onClick={() => {
          onLogin();
          router.push(`/login?next=${encodeURIComponent(isFile ? "/" : location.pathname)}`);
        }}
      >
        로그인
      </button>
      <button type="button" className="button" onClick={() => dialog.current?.close()}>
        닫기
      </button>
    </dialog>
  );
}
