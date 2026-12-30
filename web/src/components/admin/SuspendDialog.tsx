"use client";

import { useState } from "react";
import { call } from "@/lib/api";
import { ConfirmDialog } from "@/components/ConfirmDialog";

const DAYS = [1, 7, 30, 90, 365];

export function SuspendDialog({ account, onDone, onClose }: { account: { id: string; number: string }; onDone: () => void; onClose: () => void }) {
  const [days, setDays] = useState(7);
  const [reason, setReason] = useState("");
  return (
    <ConfirmDialog
      title={`${account.number} 계정을 정지할까요?`}
      action={`${days}일 정지하기`}
      ready={reason.trim() !== ""}
      onConfirm={async () => {
        await call<void>(`/api/admin/accounts/${account.id}/suspend`, { method: "POST", body: { days, reason: reason.trim() } });
        onDone();
      }}
      onClose={onClose}
    >
      <p>새 검증, 파일 올리기, AI 분석이 바로 막히고, 이 계정의 화면에 사유와 기간을 알리는 공지가 자동으로 뜹니다. 급한 일이 아니면 먼저 공지로 알려 주세요.</p>
      <div className="admin-form">
        <label className="field">
          기간
          <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
            {DAYS.map((count) => (
              <option key={count} value={count}>
                {count}일
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          사유(이용자에게 그대로 보입니다)
          <textarea rows={3} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
      </div>
    </ConfirmDialog>
  );
}
