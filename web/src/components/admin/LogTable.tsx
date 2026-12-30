"use client";

import { useState } from "react";
import { momentText } from "@/lib/admin";
import { Pager } from "./Pager";
import { useAdmin } from "./useAdmin";

interface Entry {
  at: string;
  operator: string | null;
  address: string | null;
  action: string;
  target: string | null;
  detail: string | null;
}

/** 서버의 OperatorLog.Action과 operator.sh가 적는 이름. */
const ACTIONS: Record<string, string> = {
  GRANT: "운영자 지정",
  REVOKE: "운영자 해제",
  CODE_ENTERED: "운영 화면 들어감",
  CODE_FAILED: "인증번호 틀림",
  ADDRESSES_SEEN: "접속 IP 봄",
  ACCOUNTS_SEEN: "계정 목록 봄",
  FAILURES_SEEN: "실패한 작업 봄",
  NOTICE_POSTED: "공지 올림",
  NOTICE_WITHDRAWN: "공지 삭제",
  NOTICE_RESTORED: "공지 복원",
  BANNER_ON: "배너로 띄움",
  BANNER_OFF: "배너에서 내림",
  SUSPENDED: "계정 정지",
  UNSUSPENDED: "정지 해제",
  REPORT_DONE: "신고 확인 마침",
  REPORT_REOPENED: "신고 다시 엶",
  RETRIED: "실패한 작업 다시 돌림",
  SETTINGS_CHANGED: "설정 바꿈",
};

export function LogTable() {
  const [page, setPage] = useState(0);
  const { data, previous, error } = useAdmin<{ items: Entry[]; total: number; size: number }>(`/api/admin/log?page=${page}`);
  const shown = data ?? previous;
  return (
    <>
      {error && (
        <p role="alert" className="problem admin-gap">
          {error.message}
        </p>
      )}
      {shown && (
        <div className="scroll admin-gap">
          <table className="admin-table">
            <thead>
              <tr>
                <th>시각</th>
                <th>한 일</th>
                <th>대상</th>
                <th>내용</th>
                <th>운영자</th>
                <th>IP 주소</th>
              </tr>
            </thead>
            <tbody>
              {shown.items.map((entry, index) => (
                <tr key={index}>
                  <td className="num">{momentText(entry.at)}</td>
                  <td>{ACTIONS[entry.action] ?? entry.action}</td>
                  <td className="num">{entry.target?.slice(0, 8)}</td>
                  <td className="admin-long">{entry.detail}</td>
                  <td className="num">{entry.operator ?? "서버"}</td>
                  <td className="num">{entry.address}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {shown && <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />}
    </>
  );
}
