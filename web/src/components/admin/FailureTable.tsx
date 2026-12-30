"use client";

import Link from "next/link";
import { useState } from "react";
import { countText, momentText } from "@/lib/admin";
import { call, messageOf, REPORT_NAMES, type ReportType } from "@/lib/api";
import { Pager } from "./Pager";
import { useAdmin } from "./useAdmin";

interface Failure {
  id: string;
  at: string;
  account: string | null;
  rceptNo: string | null;
  company: string | null;
  title: string | null;
  year: number | null;
  report: ReportType | null;
  ai: boolean;
  reason: string;
}

interface Page {
  reasons: { reason: string; ai: boolean; count: number }[];
  items: Failure[];
  total: number;
  size: number;
}

export function FailureTable() {
  const [reason, setReason] = useState("");
  const [page, setPage] = useState(0);
  const { data, previous, error, reload } = useAdmin<Page>(`/api/admin/failures?${new URLSearchParams({ reason, page: String(page) })}`);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState("");
  const shown = data ?? previous;
  const choose = (next: string) => {
    setReason(next);
    setPage(0);
  };
  const retry = async (id: string) => {
    setBusy(id);
    setProblem("");
    try {
      await call<void>(`/api/admin/failures/${id}/retry`, { method: "POST", body: {} });
      reload();
    } catch (failure) {
      setProblem(messageOf(failure));
    }
    setBusy("");
  };
  return (
    <>
      {(error || problem) && (
        <p role="alert" className="problem">
          {error?.message || problem}
        </p>
      )}
      {shown?.reasons.length === 0 && <p className="empty">최근 30일에 실패한 작업이 없습니다.</p>}
      {shown && shown.reasons.length > 0 && (
        <>
          <label className="field admin-search">
            실패한 이유
            <select value={reason} onChange={(event) => choose(event.target.value)}>
              <option value="">모두 ({countText(shown.reasons.reduce((sum, row) => sum + row.count, 0))})</option>
              {shown.reasons.map((row) => (
                <option key={`${row.reason} ${row.ai}`} value={row.reason}>
                  {row.ai ? "AI 분석" : "검증"}: {row.reason} ({countText(row.count)})
                </option>
              ))}
            </select>
          </label>
          <div className="scroll">
            <table className="admin-table">
              <thead>
                <tr>
                  <th>시각</th>
                  <th>계정</th>
                  <th>공시</th>
                  <th>작업</th>
                  <th>이유</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {shown.items.map((row) => (
                  <tr key={row.id}>
                    <td className="num">{momentText(row.at)}</td>
                    <td className={row.account ? "num" : undefined}>{row.account ?? "로그인 안 함"}</td>
                    <td>{row.rceptNo && row.title ? <Link href={`/filings/${row.rceptNo}`}>{nameOf(row)}</Link> : nameOf(row)}</td>
                    <td>{row.ai ? "AI 분석" : "검증"}</td>
                    <td className="admin-long">{row.reason}</td>
                    <td>
                      <button type="button" className="link admin-act" disabled={busy !== ""} aria-label={`${nameOf(row)} 다시 돌리기`} onClick={() => retry(row.id)}>
                        다시 돌리기
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />
        </>
      )}
    </>
  );
}

function nameOf({ company, title, year, report, rceptNo }: Failure): string {
  const what = title ?? (year && report ? `${year} ${REPORT_NAMES[report]}` : rceptNo);
  return [company, what].filter(Boolean).join(" ");
}
