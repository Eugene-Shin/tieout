"use client";

import Link from "next/link";
import { useState } from "react";
import { Tabs } from "@/components/Tabs";
import { momentText } from "@/lib/admin";
import { call, messageOf } from "@/lib/api";
import { ruleText } from "@/lib/rules";
import { Pager } from "./Pager";
import { useAdmin } from "./useAdmin";

interface Report {
  id: number;
  at: string;
  rceptNo: string | null;
  company: string | null;
  rule: string | null;
  verdict: string | null;
  item: string | null;
  note: string;
  done: boolean;
}

export function ReportList() {
  const [done, setDone] = useState(false);
  const [page, setPage] = useState(0);
  const { data, previous, error, reload } = useAdmin<{ items: Report[]; total: number; size: number }>(`/api/admin/reports?done=${done}&page=${page}`);
  const [problem, setProblem] = useState("");
  const shown = data ?? previous;
  const mark = async (report: Report) => {
    setProblem("");
    try {
      await call<void>(`/api/admin/reports/${report.id}/done`, { method: "POST", body: { done: !report.done } });
      reload();
    } catch (failure) {
      setProblem(messageOf(failure));
    }
  };
  return (
    <>
      <Tabs
        tabs={[
          { key: "open", name: "확인할 것" },
          { key: "done", name: "확인한 것" },
        ]}
        selected={done ? "done" : "open"}
        onSelect={(key) => {
          setDone(key === "done");
          setPage(0);
        }}
      />
      {(error || problem) && (
        <p role="alert" className="problem admin-gap">
          {error?.message || problem}
        </p>
      )}
      {shown?.total === 0 && <p className="empty">{done ? "확인한 신고가 없습니다." : "확인할 신고가 없습니다."}</p>}
      {shown?.items.map((report) => (
        <article key={report.id} className="past-notice admin-report">
          <h2>{report.rceptNo ? <Link href={`/filings/${report.rceptNo}`}>{report.company ?? report.rceptNo}</Link> : "공시 전 파일"}</h2>
          <small>{[momentText(report.at).slice(0, 10), report.verdict, report.rule && ruleText(report.rule).name, report.item].filter(Boolean).join(", ")}</small>
          <p>{report.note}</p>
          <button type="button" className="button" onClick={() => mark(report)}>
            {report.done ? "다시 확인하기" : "확인 마침"}
          </button>
        </article>
      ))}
      {shown && <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />}
      <p className="fine">누가 보냈는지는 기록하지 않습니다. 신고는 1년 뒤에 지워집니다.</p>
    </>
  );
}
