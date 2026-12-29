"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import { TestNotice } from "./TestNotice";

export function LoginDialog({ onLogin, onClose }: { onLogin: () => void; onClose: () => void }) {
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
      <p>AI 분석은 로그인 후 이용할 수 있습니다. 분석 결과는 검증 목록에 저장됩니다.</p>
      <TestNotice />
      <button
        type="button"
        className="primary"
        onClick={() => {
          onLogin();
          router.push(`/login?next=${encodeURIComponent(location.pathname)}`);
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
