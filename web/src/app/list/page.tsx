"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Chevron } from "@/components/icons";
import { useSession } from "@/components/SessionProvider";
import { Tabs } from "@/components/Tabs";
import { REPORT_NAMES, type Verification, type VerificationPage } from "@/lib/api";
import { keepRegistered, registeredNow } from "@/lib/registered";
import { useGet } from "@/lib/useGet";
import { dateText, stepOf, VERIFY_STEPS } from "@/lib/view";

type Filter = "ALL" | "RUNNING" | "DONE" | "FAILED";

const isRunning = (item: Verification) => item.state === "QUEUED" || item.state === "RUNNING";
const again = (page: VerificationPage) => (page.items.some(isRunning) ? 2000 : 0);

export default function Page() {
  const router = useRouter();
  const { session } = useSession();
  const [filter, setFilter] = useState<Filter>("ALL");
  const [text, setText] = useState("");
  const [wanted, setWanted] = useState("");
  const [page, setPage] = useState(0);
  const [registered] = useState(registeredNow);
  const signedIn = Boolean(session?.logins);
  useEffect(() => () => keepRegistered(null), []);
  useEffect(() => {
    if (session && !session.logins) router.replace("/login?next=/list");
  }, [session, router]);
  useEffect(() => {
    const timer = setTimeout(() => setWanted(text.trim()), 250);
    return () => clearTimeout(timer);
  }, [text]);

  const query = new URLSearchParams({ page: String(page), q: wanted });
  if (filter !== "ALL") query.set("status", filter);
  const { data, previous, error } = useGet<VerificationPage>(signedIn ? `/api/verifications?${query}` : null, again);
  const shown = data ?? previous;
  if (!signedIn) return null;
  const last = shown ? Math.max(0, Math.ceil(shown.total / shown.size) - 1) : 0;

  return (
    <main className="wrap page">
      <div className="page-head">
        <h1 className="page-title">
          검증 목록 {shown && <span className="num">{shown.total}</span>}
        </h1>
        <Link href="/?tab=many" className="button">
          여러 건 등록
        </Link>
      </div>
      {registered && (
        <p role="status" className="registered">
          {registered.left.length > 0 && `${registered.lines}건 중 `}
          {registered.added}건을 등록했습니다.
          {registered.added + registered.left.length < registered.lines && " 같은 회사를 적은 줄은 한 건으로 합쳤습니다."}
          {registered.left.length > 0 && ` 등록하지 않은 ${registered.left.length}건: ${registered.left.join(", ")}`}
        </p>
      )}
      <Tabs
        tabs={[
          { key: "ALL", name: "전체" },
          { key: "RUNNING", name: "진행 중" },
          { key: "DONE", name: "완료" },
          { key: "FAILED", name: "실패" },
        ]}
        selected={filter}
        onSelect={(key: Filter) => {
          setFilter(key);
          setPage(0);
        }}
      />
      <input
        type="search"
        className="search"
        value={text}
        maxLength={100}
        placeholder="회사명, 접수번호 검색"
        aria-label="회사명, 접수번호 검색"
        onChange={(event) => {
          setText(event.target.value);
          setPage(0);
        }}
      />
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {shown && (
        <div className="tape sheet">
          {shown.items.map((item) => (
            <Item key={item.id} item={item} />
          ))}
          {shown.items.length === 0 && <p className="empty">해당하는 검증이 없습니다.</p>}
        </div>
      )}
      {last > 0 && (
        <div className="pages">
          <button type="button" className="step-button" aria-label="이전 쪽" disabled={page === 0} onClick={() => setPage(page - 1)}>
            <Chevron back dim={page === 0} />
          </button>
          <span className="num">
            {page + 1}/{last + 1}
          </span>
          <button type="button" className="step-button" aria-label="다음 쪽" disabled={page >= last} onClick={() => setPage(page + 1)}>
            <Chevron dim={page >= last} />
          </button>
        </div>
      )}
    </main>
  );
}

function Item({ item }: { item: Verification }) {
  const title = item.title ?? [item.year, item.report && REPORT_NAMES[item.report]].filter(Boolean).join(" ");
  const step = stepOf(item);
  const state = { QUEUED: "대기", RUNNING: "검증 중", DONE: "완료", FAILED: "실패" }[item.state];
  const inside = (
    <>
      <span>
        <b>{item.company ?? `접수번호 ${item.rceptNo}`}</b>
        <small>{[title, item.company && item.rceptNo].filter(Boolean).join(", ")}</small>
        {item.newYear && <small>{item.newYear} 사업연도 공시 분석 및 규칙 반영 중</small>}
      </span>
      <span className="item-state">{state}</span>
      <span className="item-result">
        {isRunning(item) && (
          <>
            <small>{item.state === "QUEUED" && step === 3 ? "AI 분석 대기" : VERIFY_STEPS[step]}</small>
            <span className="item-bar">
              <i style={{ width: `${step * 30}%` }} />
            </span>
          </>
        )}
        {item.state === "DONE" && (
          <span className="item-counts">
            <span>
              지적사항 <b className="num">{item.issues}</b>
            </span>
            <span>
              오류 <b className="num">{item.errors}</b>
            </span>
            <span>
              검증 불가 <b className="num">{item.unverifiable}</b>
            </span>
          </span>
        )}
        {item.state === "FAILED" && <span className="item-failure">{item.failure}</span>}
      </span>
      <span className="item-date num">{dateText(item.createdAt).slice(6)}</span>
      {item.issues !== null && <Chevron dim />}
    </>
  );
  // AI 분석을 기다리는 동안에도 코드 검증 결과는 볼 수 있다.
  return item.issues === null ? (
    <div className="item">{inside}</div>
  ) : (
    <Link href={`/results/${item.id}`} className="item">
      {inside}
    </Link>
  );
}
