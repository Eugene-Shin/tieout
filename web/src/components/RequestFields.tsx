"use client";

import { useState } from "react";
import { REPORT_NAMES, type ReportType } from "@/lib/api";
import type { Years } from "@/lib/years";
import { useSession } from "./SessionProvider";

export type Mode = "company" | "number";

const FIRST_YEAR = 2011;

export function Modes({ mode, onSelect }: { mode: Mode; onSelect: (mode: Mode) => void }) {
  return (
    <div className="modes" role="group" aria-label="입력 방식">
      {(["company", "number"] as const).map((key) => (
        <button key={key} type="button" className={key === mode ? "mode mode-on" : "mode"} aria-pressed={key === mode} onClick={() => onSelect(key)}>
          {key === "company" ? "회사명" : "접수번호"}
        </button>
      ))}
    </div>
  );
}

/** 어느 해의 어느 보고서인지. */
export function usePeriod({ current, filed }: Years) {
  const { session } = useSession();
  const open = session?.reports ?? ["ANNUAL"];
  const reports = (Object.keys(REPORT_NAMES) as ReportType[]).filter((value) => open.includes(value));
  const [year, setYear] = useState(filed);
  const [report, setReport] = useState<ReportType>("ANNUAL");
  // 올해 사업보고서는 내년에 나온다.
  const last = report === "ANNUAL" ? current - 1 : current;
  const years = Array.from({ length: last - FIRST_YEAR + 1 }, (_, i) => last - i);
  const fields = (faded: boolean) => (
    <div className="pair">
      <label className="field">
        사업연도
        <select className={faded ? "faded" : undefined} value={Math.min(year, last)} onChange={(e) => setYear(Number(e.target.value))}>
          {years.map((value) => (
            <option key={value}>{value}</option>
          ))}
        </select>
      </label>
      <label className="field">
        보고서
        <select className={faded ? "faded" : undefined} value={report} onChange={(e) => setReport(e.target.value as ReportType)}>
          {reports.map((value) => (
            <option key={value} value={value}>
              {REPORT_NAMES[value]}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
  return { year: Math.min(year, last), report, fields, setYear, setReport };
}
