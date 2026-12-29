"use client";

import Link from "next/link";
import { useState } from "react";
import { roundAmount } from "@/lib/amount";
import type { MatrixRow, Result } from "@/lib/result";
import { cellTag, COLUMNS, GROUP_NAME, periodText, SHORT_VERDICT, shownPeriod } from "@/lib/view";
import { Check } from "./icons";

const ALL = "전체";
const CELL_CLASS: Record<string, string> = { 오류: "cell-e", "불일치 가능성": "cell-p", "검토 필요": "cell-r" };

/** 주요 계정마다 어떤 비교를 했고 어디가 어긋났는지 한눈에 본다. */
export function Matrix({ result, hrefOf }: { result: Result; hrefOf: (id: number) => string }) {
  const [filter, setFilter] = useState(ALL);
  const matrix = result.matrix;
  if (!matrix) return null;
  const groups = [...new Set(result.issues.map((issue) => GROUP_NAME[issue.group]))];
  const filters = [ALL, ...Object.values(GROUP_NAME).filter((name) => groups.includes(name)), "검증 불가"];

  const cellOf = (row: MatrixRow, key: (typeof COLUMNS)[number]["key"]) => {
    const cell = row.cells[key];
    if (!cell) return <td key={key} className="not-applied" title="해당 없음" />;
    const issue = result.issues.find((found) => found.id === cell.issue);
    const picked = filter === ALL || filter === (issue ? GROUP_NAME[issue.group] : cell.verdict);
    const faint = picked ? "" : "faint";
    if (issue) {
      const { reported, computed } = shownPeriod(issue, matrix.period);
      // 앞 열의 금액과 다른 쪽을 보인다.
      const other = computed === row.amount ? reported : computed;
      return (
        <td key={key} className="found">
          <Link href={hrefOf(issue.id)} className={`cell ${CELL_CLASS[cell.verdict]} ${faint}`} aria-label={`${row.account}, ${issue.verdict}`}>
            {cellTag(issue) && <small>{cellTag(issue)}</small>}
            <span className="num">{other && roundAmount(other)}</span>
            <span className="short">{SHORT_VERDICT[cell.verdict]}</span>
          </Link>
        </td>
      );
    }
    if (cell.verdict === "일치") {
      return (
        <td key={key}>
          {cell.linked && <small className={`ai-cell ${faint}`}>AI 매칭</small>}
          <Check className={faint} />
        </td>
      );
    }
    return (
      <td key={key} className="not-verified" title="검증 불가">
        <span className="sr">검증 불가</span>
      </td>
    );
  };

  return (
    <>
      <div className="filters">
        {filters.map((name) => (
          <button key={name} type="button" className={name === filter ? "filter filter-on" : "filter"} aria-pressed={name === filter} onClick={() => setFilter(name)}>
            {name}
          </button>
        ))}
      </div>
      <div className="tape sheet" style={{ paddingInline: "clamp(12px, 2.4vw, 28px)" }}>
        <table className="matrix">
          <thead>
            <tr>
              <th scope="col">계정과목</th>
              <th scope="col" className="amount">
                금액
              </th>
              {COLUMNS.map((column) => (
                <th key={column.key} scope="col">
                  <span className="long">{column.name}</span>
                  <span className="short">{column.short}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {matrix.rows.map((row, index) => (
              <tr key={index}>
                <th scope="row">{row.account}</th>
                <td className="amount num">{row.amount && roundAmount(row.amount)}</td>
                {COLUMNS.map((column) => cellOf(row, column.key))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="key">
        {["오류", "불일치 가능성", "검토 필요", "검증 불가"].map((name, index) => (
          <span key={name} className={`v v-${"eprn"[index]}`}>
            {name}
          </span>
        ))}
        <span className="key-box">
          <i />
          해당 없음
        </span>
        <span>
          {matrix.scope}, {periodText(matrix.period)}, 단위: 백만원
        </span>
      </div>
    </>
  );
}
