"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { roundAmount } from "@/lib/amount";
import { byRule, describeItem, itemPlace, latestAmount, matches, tablesOf } from "@/lib/details";
import type { DetailItem, Details } from "@/lib/result";
import { ruleText } from "@/lib/rules";
import type { DetailsState } from "@/lib/useDetails";
import { adviceOf, relatedText } from "@/lib/unverified";
import { VERDICT_CLASS } from "@/lib/view";
import { Chevron } from "./icons";

/** 목록에서 한 번에 보이는 수. */
const PAGE = 50;

/** 비교 하나. 누르면 견준 금액과 원문 위치를 보인다. */
export function ItemRow({ item, open = false, inCell = false }: { item: DetailItem; open?: boolean; inCell?: boolean }) {
  const [shown, setShown] = useState(open);
  const amount = latestAmount(item);
  return (
    <details className="item-detail" open={shown} onToggle={(event) => setShown(event.currentTarget.open)}>
      <summary>
        <span>
          {inCell && item.verdict === "검증 불가" && <span className={VERDICT_CLASS[item.verdict]}>{item.verdict}</span>}{" "}
          <b>{inCell ? ruleText(item.rule).name : item.account}</b>
          {item.link && <> <span className="ai-mark">AI 매칭</span></>}
          <small>{itemPlace(item)}</small>
        </span>
        <span className="num">{amount && roundAmount(amount)}</span>
        <Chevron dim />
      </summary>
      {shown && (item.verdict === "검증 불가" ? <UnverifiedBody item={item} /> : <ItemBody item={item} />)}
    </details>
  );
}

function ItemBody({ item }: { item: DetailItem }) {
  const view = describeItem(item);
  return (
    <div className="item-body">
      <p>{item.reason}</p>
      {view.expression && <p>{view.expression}</p>}
      {view.rows.length > 0 && (
        <div className="scroll">
          <table className="lines">
            <thead>
              <tr>
                <th scope="col">{view.heading}</th>
                <th scope="col">금액({view.unit})</th>
              </tr>
            </thead>
            <tbody>
              {view.rows.map((row, index) => (
                <tr key={index} className={row.marked ? "marked" : undefined}>
                  <th scope="row">
                    {row.label}
                    <small title={row.file}>{[row.name, row.place].filter(Boolean).join(", ")}</small>
                  </th>
                  <td className="num">{row.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {view.notes.map((note) => (
        <p key={note} className="item-note">
          {note}
        </p>
      ))}
    </div>
  );
}

/** 왜 검증하지 못했고, 그 계정을 달리 확인한 것이 있는지, 사람이 무엇을 보면 되는지. */
function UnverifiedBody({ item }: { item: DetailItem }) {
  const { heading, rows, unit, notes } = describeItem(item);
  const { why, check } = adviceOf(item);
  const related = relatedText(item);
  return (
    <div className="item-body">
      <p>{why}</p>
      {rows.length > 0 && (
        <div className="scroll">
          <table className="lines">
            <thead>
              <tr>
                <th scope="col">{heading}</th>
                <th scope="col">금액({unit})</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={index}>
                  <th scope="row">
                    {row.label}
                    <small title={row.file}>{[row.name, row.place].filter(Boolean).join(", ")}</small>
                  </th>
                  <td className="num">{row.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {notes.map((note) => (
        <p key={note} className="item-note">
          {note}
        </p>
      ))}
      {item.tables && (
        <ul className="note-tables" tabIndex={0} aria-label="해당하는 표">
          {tablesOf(item).map(([name, places]) => (
            <li key={name}>
              {name}
              <small>{places}</small>
            </li>
          ))}
        </ul>
      )}
      <dl className="advice">
        {related.length > 0 && (
          <>
            <dt>다른 비교</dt>
            <dd>
              {related.map((text) => (
                <span key={text}>{text}</span>
              ))}
            </dd>
          </>
        )}
        {check && (
          <>
            <dt>확인할 것</dt>
            <dd>{check}</dd>
          </>
        )}
      </dl>
    </div>
  );
}

/** 목록을 읽는 동안이나 읽지 못했을 때. */
export function Loading({ details: { problem, retry } }: { details: DetailsState }) {
  if (!problem) return <div className="empty">불러오는 중</div>;
  return (
    <div className="empty" role="alert">
      {problem}{" "}
      <button type="button" className="link" onClick={retry}>
        다시 시도
      </button>
    </div>
  );
}

/** 긴 목록을 나누어 보인다. */
export function ItemList({ items, first = PAGE }: { items: DetailItem[]; first?: number }) {
  const [count, setCount] = useState(first);
  const left = items.length - count;
  return (
    <>
      {items.slice(0, count).map((item, index) => (
        <ItemRow key={index} item={item} />
      ))}
      {left > 0 && (
        <button type="button" className="more" onClick={() => setCount(count + PAGE)}>
          더 보기 <span className="num">({left.toLocaleString("en-US")}건 남음)</span>
        </button>
      )}
    </>
  );
}

/** 일치한 비교 전부. 규칙별로 묶고 계정과목으로 찾는다. */
export function ConsistentList({ details }: { details: Details }) {
  const [text, setText] = useState("");
  const consistent = details.items.filter((item) => item.verdict === "일치");
  const found = text.trim() ? consistent.filter((item) => matches(item, text)) : consistent;
  return (
    <>
      <input type="search" className="search" aria-label="계정과목 검색" placeholder="계정과목 검색" value={text} onChange={(event) => setText(event.target.value)} />
      <div className="tape sheet">
        {byRule(found).map(([name, items]) => (
          <details key={`${name} ${text.trim() !== ""}`} className="reason" open={text.trim() !== ""}>
            <summary>
              <span>{name}</span>
              <b className="num">{items.length.toLocaleString("en-US")}</b>
              <Chevron dim />
            </summary>
            <div className="sub">
              <ItemList key={text} items={items} />
            </div>
          </details>
        ))}
        {found.length === 0 && <p className="empty">{consistent.length ? "검색한 계정과목이 없습니다." : "일치한 비교가 없습니다."}</p>}
      </div>
      <p className="fine">목록의 금액은 백만원 단위로 반올림한 값입니다. 항목을 열면 공시된 금액을 볼 수 있습니다.</p>
    </>
  );
}

/** 대조표 한 칸에서 한 비교를 모두 보인다. */
export function CellDialog({ title, column, onClose, children }: { title: string; column: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="dialog cell-dialog"
      aria-labelledby="cell-title"
      onClose={onClose}
      onClick={(event) => event.target === dialog.current && dialog.current?.close()}
    >
      <div className="cell-head">
        <h2 id="cell-title">
          {title} <span>{column}</span>
        </h2>
        <button type="button" className="step-button" aria-label="닫기" onClick={() => dialog.current?.close()}>
          <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M2 2l12 12M14 2L2 14" />
          </svg>
        </button>
      </div>
      <div className="cell-body">{children}</div>
    </dialog>
  );
}
