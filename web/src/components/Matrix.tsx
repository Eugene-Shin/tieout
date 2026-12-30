"use client";

import Link from "next/link";
import { useState } from "react";
import { roundAmount } from "@/lib/amount";
import type { Column, MatrixRow, Result } from "@/lib/result";
import { ruleText } from "@/lib/rules";
import { cellTag, COLUMNS, GROUP_NAME, periodText, SHORT_VERDICT, shownPeriod, VERDICT_CLASS } from "@/lib/view";
import type { DetailsState } from "@/lib/useDetails";
import { CellDialog, ItemRow, Loading } from "./Comparisons";
import { Check, Chevron } from "./icons";

const ALL = "전체";
const CELL_CLASS: Record<string, string> = { 오류: "cell-e", "불일치 가능성": "cell-p", "검토 필요": "cell-r" };

/** 주요 계정마다 어떤 비교를 했고 어디가 어긋났는지 한눈에 본다. */
export function Matrix({ result, details, hrefOf }: { result: Result; details: DetailsState; hrefOf: (id: number) => string }) {
  const [filter, setFilter] = useState(ALL);
  const [opened, setOpened] = useState<{ row: number; column: Column } | null>(null);
  const matrix = result.matrix;
  if (!matrix) return null;
  const groups = [...new Set(result.issues.map((issue) => GROUP_NAME[issue.group]))];
  const filters = [ALL, ...Object.values(GROUP_NAME).filter((name) => groups.includes(name)), "검증 불가"];

  const cellOf = (row: MatrixRow, index: number, key: Column) => {
    const cell = row.cells[key];
    if (!cell) return <td key={key} className="not-applied" title="해당 없음" />;
    const issue = result.issues.find((found) => found.id === cell.issue);
    const picked = filter === ALL || filter === (issue ? GROUP_NAME[issue.group] : cell.verdict);
    const faint = picked ? "" : "faint";
    const name = COLUMNS.find((column) => column.key === key)!.name;
    const others = Boolean(cell.others) && <small className="others">외 {cell.others}건</small>;
    const open = () => {
      details.read();
      setOpened({ row: index, column: key });
    };
    if (issue) {
      const { reported, computed } = shownPeriod(issue, matrix.period);
      // 앞 열의 금액과 다른 쪽을 보인다.
      const other = computed === row.amount ? reported : computed;
      const style = `cell ${CELL_CLASS[cell.verdict]} ${faint}`;
      const content = (
        <>
          {cellTag(issue) && <small>{cellTag(issue)}</small>}
          <span className="num">{other && roundAmount(other)}</span>
          <span className="short">{SHORT_VERDICT[cell.verdict]}</span>
          {others}
        </>
      );
      return (
        <td key={key} className="found">
          {others && details.has ? (
            <button type="button" className={style} aria-label={`${row.account}, ${issue.verdict} 외 ${cell.others}건`} onClick={open}>
              {content}
            </button>
          ) : (
            <Link href={hrefOf(issue.id)} className={style} aria-label={`${row.account}, ${issue.verdict}`}>
              {content}
            </Link>
          )}
        </td>
      );
    }
    if (cell.verdict === "일치") {
      const content = (
        <>
          {cell.linked && <small className={`ai-cell ${faint}`}>AI 매칭</small>}
          <Check className={faint} />
          {others}
        </>
      );
      if (!details.has) return <td key={key}>{content}</td>;
      return (
        <td key={key} className="found">
          <button type="button" className="cell cell-plain" aria-label={`${row.account}, ${name}, 일치`} onClick={open}>
            {content}
          </button>
        </td>
      );
    }
    if (details.has) {
      return (
        <td key={key} className="found not-verified">
          <button type="button" className="cell cell-plain" aria-label={`${row.account}, ${name}, 검증 불가`} title="검증 불가" onClick={open}>
            {others}
          </button>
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
                <th scope="row">
                  {row.account}
                  {row.amount && <small className="under num">{roundAmount(row.amount)}</small>}
                </th>
                <td className="amount num">{row.amount && roundAmount(row.amount)}</td>
                {COLUMNS.map((column) => cellOf(row, index, column.key))}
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
          <span>해당 없음(비교할 규칙이나 금액이 없는 칸, 일치 건수에 포함하지 않음)</span>
        </span>
        <span>
          {matrix.scope}, {periodText(matrix.period)}, 단위: 백만원
        </span>
      </div>
      {opened && (
        <CellDialog
          title={matrix.rows[opened.row]!.account}
          column={COLUMNS.find((column) => column.key === opened.column)!.name}
          onClose={() => setOpened(null)}
        >
          <CellContent result={result} details={details} {...opened} hrefOf={hrefOf} />
        </CellDialog>
      )}
    </>
  );
}

function CellContent({ result, details, row, column, hrefOf }: { result: Result; details: DetailsState; row: number; column: Column; hrefOf: (id: number) => string }) {
  if (!details.data) return <Loading details={details} />;
  const { issues, items } = details.data.cells[row]![column]!;
  const shown = items.map((place) => details.data!.items[place]!);
  return (
    <>
      {result.issues
        .filter((issue) => issues.includes(issue.id))
        .map((issue) => (
          <Link key={issue.id} href={hrefOf(issue.id)} className="cell-issue">
            <span className={VERDICT_CLASS[issue.verdict]}>{issue.verdict}</span>
            <span>
              <b>{ruleText(issue.rule).name}</b>
              <small>{shownPeriod(issue, result.matrix!.period).reason.split(". ")[0]}</small>
            </span>
            <Chevron dim />
          </Link>
        ))}
      {shown
        // 검증하지 못한 까닭이 맞은 비교에 묻히지 않게 앞에 둔다.
        .toSorted((a, b) => Number(a.verdict === "일치") - Number(b.verdict === "일치"))
        .map((item, index) => (
          <ItemRow key={index} item={item} open={shown.length <= 2 && !issues.length} inCell />
        ))}
    </>
  );
}
