"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { messageOf } from "@/lib/api";

/** 되돌아볼 틈을 주고 실행한다. 실패하면 창을 닫지 않고 까닭을 보인다. */
export function ConfirmDialog({
  title,
  action,
  ready = true,
  children,
  onConfirm,
  onClose,
}: {
  title: string;
  /** 실행하는 단추의 이름. */
  action: string;
  ready?: boolean;
  children: ReactNode;
  onConfirm: () => Promise<void>;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const confirm = async () => {
    setBusy(true);
    setProblem("");
    try {
      await onConfirm();
      dialog.current?.close();
    } catch (error) {
      setProblem(messageOf(error));
    }
    setBusy(false);
  };
  return (
    <dialog ref={dialog} className="dialog admin-dialog" aria-label={title} onClose={onClose}>
      <h2>{title}</h2>
      {children}
      {problem && (
        <p role="alert" className="problem">
          {problem}
        </p>
      )}
      <button type="button" className="primary" disabled={busy || !ready} onClick={confirm}>
        {action}
      </button>
      <button type="button" className="button" disabled={busy} onClick={() => dialog.current?.close()}>
        취소
      </button>
    </dialog>
  );
}
