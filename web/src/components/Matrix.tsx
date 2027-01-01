"use client";

import Link from "next/link";
import { Fragment, useState } from "react";
import { roundAmount } from "@/lib/amount";
import type { Column, Issue, MatrixCell, MatrixRow, Result, Verdict } from "@/lib/result";
import { ruleText } from "@/lib/rules";
import { cellAmount, cellTag, COLUMNS, endBefore, GROUP_NAME, SHORT_VERDICT, shownPeriod, VERDICT_CLASS } from "@/lib/view";
import type { DetailsState } from "@/lib/useDetails";
import { CellDialog, ItemRow, Loading } from "./Comparisons";
import { Check, Chevron } from "./icons";

const ALL = "전체";
const NOT_VERIFIED = "검증 불가";
const CELL_CLASS: Record<Verdict, string> = {
  일치: "cell-plain",
  오류: "cell-e",
  "불일치 가능성": "cell-p",
  "검토 필요": "cell-r",
  "검증 불가": "cell-plain cell-n",
};

type Side = "now" | "before";
const SIDE_NAME: Record<Side, string> = { now: "당기", before: "전기" };

interface View {
  scope: string;
  /** 화면이 좁을 때 보이는 기간. 넓으면 둘을 나란히 보인다. */
  side: Side;
}

const sideOf = (row: MatrixRow, side: Side) => (side === "now" ? row : row.before);
const issuesOf = ({ issue, issues }: MatrixCell) => issues ?? (issue === null ? [] : [issue]);

/** 주요 계정마다 어떤 비교를 했고 어디가 어긋났는지 한눈에 본다. */
export function Matrix({ result, details, hrefOf }: { result: Result; details: DetailsState; hrefOf: (id: number) => string }) {
  const [filter, setFilter] = useState(ALL);
  const [chosen, setChosen] = useState<View | null>(null);
  const [opened, setOpened] = useState<{ row: number; side: Side; column: Column } | null>(null);
  const matrix = result.matrix;
  if (!matrix) return null;

  const scopeOf = (row: MatrixRow) => row.scope ?? matrix.scope;
  const scopes = [...new Set(matrix.rows.map(scopeOf))];
  const sides: Side[] = matrix.rows.some((row) => Object.keys(row.before?.cells ?? {}).length) ? ["now", "before"] : ["now"];
  const views = scopes.flatMap((scope) => sides.map((side): View => ({ scope, side })));
  const cellsIn = (view: Partial<View>) =>
    matrix.rows
      .filter((row) => !view.scope || scopeOf(row) === view.scope)
      .flatMap((row) => sides.filter((side) => !view.side || side === view.side).flatMap((side) => Object.values(sideOf(row, side)?.cells ?? {})));
  const idsIn = (view: Partial<View>) => new Set(cellsIn(view).flatMap(issuesOf));

  // 심한 지적이 있는 쪽을 먼저 연다. 지적은 심한 것이 앞이다.
  const worst = result.issues.find((issue) => idsIn({}).has(issue.id));
  const view = chosen ?? views.find((found) => worst && idsIn(found).has(worst.id)) ?? views[0] ?? { scope: matrix.scope, side: "now" };

  const isPicked = (cell: MatrixCell, name: string) => {
    if (name === ALL) return true;
    if (cell.issue === null) return cell.verdict === name;
    return result.issues.some((issue) => issuesOf(cell).includes(issue.id) && GROUP_NAME[issue.group] === name);
  };
  const has = (found: Partial<View>, name: string) => cellsIn(found).some((cell) => isPicked(cell, name));
  const filters = [ALL, ...[...Object.values(GROUP_NAME), NOT_VERIFIED].filter((name) => has({}, name))];
  const missing = result.issues.length - idsIn({}).size;

  // 억 원 단위 회사의 금액은 나란히 놓은 칸에 들어간다. 조 단위는 넘쳐서 칸에 판정만 적는다.
  const isLong = matrix.rows.some((row) => sides.some((side) => roundAmount(sideOf(row, side)?.amount ?? "0").length > 8));

  /** 필터에 드는 칸이 지금 보이는 쪽에 없으면 있는 쪽으로 옮긴다. */
  const pickFilter = (name: string) => {
    const other = { ...view, side: view.side === "now" ? "before" : "now" } as const;
    setFilter(name);
    setChosen([view, other, ...views].find((found) => has(found, name)) ?? view);
  };
  const pickView = (next: View) => {
    const kept = next.scope === view.scope ? [next] : [next, ...views.filter((found) => found.scope === next.scope)];
    const found = kept.find((one) => has(one, filter));
    if (!found) setFilter(ALL);
    setChosen(found ?? next);
  };

  const hasDifference = matrix.rows.some(
    (row) =>
      scopeOf(row) === view.scope &&
      sides.some((side) => {
        const shown = sideOf(row, side);
        return Object.values(shown?.cells ?? {}).some((cell) => {
          const issue = result.issues.find((found) => found.id === cell.issue);
          return issue && cellAmount(issue, shown!.amount, endOf(issue, side, matrix.period))?.isDifference;
        });
      }),
  );

  const cellOf = (row: MatrixRow, index: number, side: Side, column: (typeof COLUMNS)[number]) => {
    const shown = sideOf(row, side);
    const cell = shown?.cells[column.key];
    const key = `${side}-${column.key}`;
    if (!cell) return <td key={key} className={`of-${side} not-applied`} title="해당 없음" />;
    const issue = result.issues.find((found) => found.id === cell.issue);
    const picked = isPicked(cell, filter);
    const style = `cell ${CELL_CLASS[cell.verdict]} ${picked ? "" : "faint"}`;
    const others = Boolean(cell.others) && <small className="others">외 {cell.others}건</small>;
    const when = side === "now" ? "" : "전기";
    const figure = issue ? cellAmount(issue, shown.amount, endOf(issue, side, matrix.period)) : null;
    const name = issue
      ? [row.account, when, issue.verdict, figure?.isDifference && `차이 ${figure.text}`].filter(Boolean).join(", ")
      : `${row.account}, ${[when, column.name].filter(Boolean).join(" ")}, ${cell.verdict}`;
    const content = (
      <>
        {issue ? (
          <IssueCell tag={cellTag(issue)} text={figure?.text} verdict={cell.verdict} />
        ) : cell.verdict === "일치" ? (
          <>
            {cell.linked && <small className="ai-cell">AI 매칭</small>}
            <Check />
          </>
        ) : (
          filter === NOT_VERIFIED && <span className="cell-name">검증 불가</span>
        )}
        {others}
      </>
    );
    return (
      <td key={key} className={`of-${side} found`} title={cell.verdict === NOT_VERIFIED ? NOT_VERIFIED : figure?.isDifference ? `차이 ${figure.text}` : undefined}>
        {/* 고른 필터에 드는 칸만 누를 수 있다. */}
        {picked && issue && !(others && details.has) ? (
          <Link href={hrefOf(issue.id)} className={style} aria-label={name}>
            {content}
          </Link>
        ) : picked && details.has ? (
          <button
            type="button"
            className={style}
            aria-label={issue ? `${name} 외 ${cell.others}건` : name}
            onClick={() => {
              details.read();
              setOpened({ row: index, side, column: column.key });
            }}
          >
            {content}
          </button>
        ) : (
          <span className={style}>
            {cell.verdict !== "일치" && <span className="sr">{cell.verdict}</span>}
            {content}
          </span>
        )}
      </td>
    );
  };

  return (
    <>
      {views.length > 1 && (
        <div className="views">
          {scopes.length > 1 && (
            <div className="view-switch" role="group" aria-label="재무제표">
              {scopes.map((scope) => (
                <button key={scope} type="button" aria-pressed={scope === view.scope} onClick={() => pickView({ ...view, scope })}>
                  {scope} <small>지적 {idsIn({ scope }).size}건</small>
                </button>
              ))}
            </div>
          )}
          {sides.length > 1 && (
            <div className="view-switch side-switch" role="group" aria-label="기간">
              {sides.map((side) => (
                <button key={side} type="button" aria-pressed={side === view.side} onClick={() => pickView({ ...view, side })}>
                  {SIDE_NAME[side]} <small>지적 {idsIn({ scope: view.scope, side }).size}건</small>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
      <div className="filters">
        {filters.map((name) => (
          <button key={name} type="button" className={name === filter ? "filter filter-on" : "filter"} aria-pressed={name === filter} onClick={() => pickFilter(name)}>
            {name}
          </button>
        ))}
      </div>
      <div className="tape sheet" style={{ paddingInline: "clamp(12px, 2.4vw, 28px)" }}>
        <table className={["matrix", sides.length > 1 && `both shows-${view.side}`, isLong && "both-long"].filter(Boolean).join(" ")}>
          <caption>
            <div>
              <span>
                {view.scope}
                <span className="of-now">, {matrix.periodName}</span>
                {sides.length > 1 && <span className="of-before">, 전기 열은 그 이전 기간도 포함</span>}
              </span>
              <span>단위: 백만원</span>
            </div>
          </caption>
          <thead>
            <tr>
              <th scope="col">계정과목</th>
              {sides.flatMap((side) => [
                <th key={side} scope="col" className={`of-${side} amount`}>
                  {sides.length > 1 && SIDE_NAME[side]} 금액
                </th>,
                ...COLUMNS.map((column) => (
                  <th key={`${side}-${column.key}`} scope="col" className={`of-${side}`}>
                    {side === "before" && <span className="sr">전기 </span>}
                    <span className="long">{column.name}</span>
                    <span className="short">{column.short}</span>
                  </th>
                )),
              ])}
            </tr>
          </thead>
          <tbody>
            {matrix.rows.map(
              (row, index) =>
                scopeOf(row) === view.scope && (
                  <tr key={index}>
                    <th scope="row">
                      {row.account}
                      {sides.map((side) => {
                        const amount = sideOf(row, side)?.amount;
                        return (
                          amount && (
                            <small key={side} className={`of-${side} under num`}>
                              {roundAmount(amount)}
                            </small>
                          )
                        );
                      })}
                    </th>
                    {sides.flatMap((side) => {
                      const amount = sideOf(row, side)?.amount;
                      return [
                        <td key={side} className={`of-${side} amount num`}>
                          {amount && roundAmount(amount)}
                        </td>,
                        ...COLUMNS.map((column) => cellOf(row, index, side, column)),
                      ];
                    })}
                  </tr>
                ),
            )}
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
        {hasDifference && <span>반올림하면 두 금액이 같아 보이는 칸에는 차이를 원 단위로 표시</span>}
        {missing > 0 && <span>이 표에 표시되지 않은 지적사항 {missing}건은 지적사항 탭에서 확인할 수 있습니다.</span>}
      </div>
      {opened && (
        <CellDialog
          title={matrix.rows[opened.row]!.account}
          column={[COLUMNS.find((column) => column.key === opened.column)!.name, ...(sides.length > 1 ? [view.scope, SIDE_NAME[opened.side]] : [])].join(", ")}
          onClose={() => setOpened(null)}
        >
          <CellContent result={result} details={details} {...opened} hrefOf={hrefOf} />
        </CellDialog>
      )}
    </>
  );
}

const endOf = (issue: Issue, side: Side, end: string) => (side === "now" ? end : endBefore(issue, end));

function IssueCell({ tag, text, verdict }: { tag: string; text: string | undefined; verdict: Verdict }) {
  const parts = text?.replace("원", "").split(/(?<=,)/) ?? [];
  return (
    <>
      {tag && <small>{tag}</small>}
      {text ? (
        <span className="num">
          {parts.slice(0, -1).map((part, index) => (
            <Fragment key={index}>
              {part}
              <wbr />
            </Fragment>
          ))}
          <span className="figure-end">
            {parts.at(-1)}
            {text.endsWith("원") && <small className="won">원</small>}
          </span>
        </span>
      ) : (
        <span className="short">{SHORT_VERDICT[verdict]}</span>
      )}
    </>
  );
}

function CellContent({ result, details, row, side, column, hrefOf }: { result: Result; details: DetailsState; row: number; side: Side; column: Column; hrefOf: (id: number) => string }) {
  if (!details.data) return <Loading details={details} />;
  const { issues, items } = (side === "now" ? details.data.cells[row] : details.data.cells[row]?.before)![column]!;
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
              <small>{shownPeriod(issue, endOf(issue, side, result.matrix!.period)).reason.split(". ")[0]}</small>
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
