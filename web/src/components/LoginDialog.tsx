"use client";

import { useRouter } from "next/navigation";
import { type ReactNode, useEffect, useRef } from "react";

/** 로그인해야 하는 까닭을 보이고 로그인하러 보낸다. next는 로그인한 뒤 돌아올 화면. */
export function LoginDialog({ next, children, onLogin, onClose }: { next: string; children: ReactNode; onLogin: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const router = useRouter();
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  // close 이벤트는 늦게 와서, 그 사이 다시 열려던 팝업까지 닫지 않게 바로 알린다.
  const close = () => {
    dialog.current?.close();
    onClose();
  };
  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby="login-title"
      onClose={onClose}
      onClick={(event) => event.target === dialog.current && close()}
    >
      <h2 id="login-title">로그인이 필요합니다</h2>
      {children}
      <button
        type="button"
        className="primary"
        onClick={() => {
          onLogin();
          router.push(`/login?next=${encodeURIComponent(next)}`);
        }}
      >
        로그인
      </button>
      <button type="button" className="button" onClick={close}>
        닫기
      </button>
    </dialog>
  );
}
