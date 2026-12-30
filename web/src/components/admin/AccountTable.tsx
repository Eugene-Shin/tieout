"use client";

import { useState } from "react";
import { countText, momentText } from "@/lib/admin";
import { call } from "@/lib/api";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { Pager } from "./Pager";
import { SuspendDialog } from "./SuspendDialog";
import { useAdmin } from "./useAdmin";

interface Account {
  id: string;
  number: string;
  createdAt: string;
  lastAt: string;
  verifications: number;
  analyses: number;
  files: number;
  downloads: number;
  views: number;
  limits: number;
  suspendedUntil: string | null;
}

export function AccountTable() {
  const [number, setNumber] = useState("");
  const [page, setPage] = useState(0);
  const { data, previous, error, reload } = useAdmin<{ items: Account[]; total: number; size: number }>(`/api/admin/accounts?number=${number}&page=${page}`);
  const [suspending, setSuspending] = useState<Account | null>(null);
  const [freeing, setFreeing] = useState<Account | null>(null);
  const shown = data ?? previous;
  return (
    <>
      <input
        type="search"
        className="search admin-search"
        value={number}
        maxLength={8}
        placeholder="계정 번호"
        aria-label="계정 번호"
        onChange={(event) => {
          setNumber(event.target.value.toLowerCase().replace(/[^0-9a-f]/g, ""));
          setPage(0);
        }}
      />
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {shown?.total === 0 && <p className="empty">해당하는 계정이 없습니다.</p>}
      {shown && shown.total > 0 && (
        <div className="scroll">
          <table className="admin-table">
            <thead>
              <tr>
                <th>계정 번호</th>
                <th>가입</th>
                <th>마지막 이용</th>
                <th className="right">검증</th>
                <th className="right">AI 분석</th>
                <th className="right">공시 전 파일</th>
                <th className="right">엑셀</th>
                <th className="right">상세 보기</th>
                <th className="right">한도 도달</th>
                <th>정지</th>
              </tr>
            </thead>
            <tbody>
              {shown.items.map((account) => (
                <tr key={account.id} className="num">
                  <td>{account.number}</td>
                  <td>{momentText(account.createdAt)}</td>
                  <td>{momentText(account.lastAt).slice(0, 10)}</td>
                  {[account.verifications, account.analyses, account.files, account.downloads, account.views, account.limits].map((count, index) => (
                    <td key={index} className="right">
                      {countText(count)}
                    </td>
                  ))}
                  <td>
                    {account.suspendedUntil && <span>{momentText(account.suspendedUntil)}까지 </span>}
                    <button
                      type="button"
                      className="link admin-act"
                      aria-label={`${account.number} ${account.suspendedUntil ? "정지 풀기" : "정지하기"}`}
                      onClick={() => (account.suspendedUntil ? setFreeing(account) : setSuspending(account))}
                    >
                      {account.suspendedUntil ? "풀기" : "정지하기"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {shown && <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />}
      {suspending && <SuspendDialog account={suspending} onDone={reload} onClose={() => setSuspending(null)} />}
      {freeing && (
        <ConfirmDialog
          title={`${freeing.number} 계정의 정지를 풀까요?`}
          action="정지 풀기"
          onConfirm={async () => {
            await call<void>(`/api/admin/accounts/${freeing.id}/unsuspend`, { method: "POST", body: {} });
            reload();
          }}
          onClose={() => setFreeing(null)}
        >
          <p>바로 다시 이용할 수 있고, 정지를 알린 공지도 내려갑니다.</p>
        </ConfirmDialog>
      )}
      <p className="fine">어느 회사의 공시를 검증했는지는 보이지 않습니다. 상세 보기는 대조표, 일치 목록, 검증 불가를 연 수입니다.</p>
    </>
  );
}
