"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { call, messageOf } from "@/lib/api";
import { formatAmount } from "@/lib/amount";
import { type DetailsState, useDetails } from "@/lib/useDetails";
import { saveIntent } from "@/lib/intent";
import type { Issue, Result } from "@/lib/result";
import { ruleText } from "@/lib/rules";
import { reportUse } from "@/lib/uses";
import {
  barTicks,
  describeIssue,
  groupIssues,
  MATCHED_NOTE,
  reportName,
  summary,
  unmatchedOf,
  unusedRules,
  VERDICT_CLASS,
} from "@/lib/view";
import { resultWorkbook } from "@/lib/workbook";
import { xlsx, XLSX_TYPE } from "@/lib/xlsx";
import { ResultAiGuide, useCanAdvise } from "./AiGuide";
import { ConsistentList, ItemList, Loading } from "./Comparisons";
import { Chevron } from "./icons";
import { IssueDetail } from "./IssueDetail";
import { LoginDialog } from "./LoginDialog";
import { Matrix } from "./Matrix";
import { ReportButton } from "./ReportButton";
import { useSession } from "./SessionProvider";
import { Tabs } from "./Tabs";
import { useRules } from "./useRules";
import { TestNotice } from "./TestNotice";

type Tab = "issues" | "matrix" | "unverifiable";
/** 일치한 비교의 목록. 탭이 아니라 대조표나 지적사항에서 들어간다. */
const CONSISTENT = "consistent";

const TAB_NAMES: Record<Tab, string> = { issues: "지적사항", matrix: "대조표", unverifiable: "검증 불가" };

export interface ResultInfo {
  company: string;
  rceptNo: string | null;
  /** 회사 이름 옆에 붙이는 짧은 글. 예: "2026. 12. 29. 검증" */
  tag: string | null;
  /** 가상 회사의 예시인지. 신고를 받지 않는다. */
  isExample?: boolean;
  /** 결과 위에 알릴 일. */
  note: string | null;
  /** 저장한 결과의 일치와 검증 불가 목록을 읽는 주소. */
  details?: string;
  /** 이 공시의 AI 분석을 새로 맡길 수 있는지. */
  canAnalyze: boolean;
  /** 저장하지 않는 공시 전 파일의 AI 분석을 시작한다. */
  onAnalyze?: () => void;
  onStop?: () => void;
  /** 맡긴 AI 분석이 끝나지 못했는지. 까닭은 note에 있다. */
  analysisFailed?: boolean;
}

export function ResultView({ result, info }: { result: Result; info: ResultInfo }) {
  const router = useRouter();
  const path = usePathname();
  const query = useSearchParams();
  const { session } = useSession();
  const { data: rules = [] } = useRules();
  const [asking, setAsking] = useState(false);
  // 지적을 열었다 돌아와도 닫은 안내가 다시 뜨지 않게 여기에 둔다.
  const [guideOpen, setGuideOpen] = useState(true);
  const canAdvise = useCanAdvise();
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState("");

  const tab = (["matrix", "unverifiable"] as const).find((key) => key === query.get("tab")) ?? "issues";
  const listing = query.get("list") === CONSISTENT;
  const details = useDetails(result, info.details, listing || tab === "unverifiable");
  const issue = result.issues.find((found) => String(found.id) === query.get("issue"));
  const address = (next: Tab, id?: number) => {
    const params = new URLSearchParams();
    if (next !== "issues") params.set("tab", next);
    if (id) params.set("issue", String(id));
    return params.size ? `${path}?${params}` : path;
  };

  if (listing && details.has) {
    return (
      <Consistent
        details={details}
        count={result.counts.consistent}
        place={[info.company, reportName(result)].filter(Boolean).join(" ")}
        back={{ name: TAB_NAMES[tab], href: address(tab) }}
      />
    );
  }
  if (issue) {
    return (
      <IssueDetail
        key={issue.id}
        issue={issue}
        result={result}
        rule={rules.find((rule) => rule.id === issue.rule)}
        company={info.company}
        rceptNo={info.rceptNo}
        canReport={!info.isExample}
        back={{ name: TAB_NAMES[tab], href: address(tab) }}
        hrefOf={(id) => address(tab, id)}
      />
    );
  }

  const analyze = async () => {
    if (!session?.logins) return setAsking(true);
    if (info.onAnalyze) return info.onAnalyze();
    if (!info.rceptNo) return;
    setSending(true);
    setProblem("");
    try {
      const body = { rceptNo: info.rceptNo, withModel: true };
      const { id } = await call<{ id: string }>("/api/verifications", { method: "POST", body });
      router.push(`/results/${id}`);
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };
  const remember = () => info.rceptNo && saveIntent({ kind: "analyze", rceptNo: info.rceptNo });

  const save = async () => {
    setProblem("");
    try {
      const all = await details.load();
      const name = ["Tieout", info.company, reportName(result)].filter(Boolean).join("_");
      download(`${name}.xlsx`, xlsx(resultWorkbook(result, { ...info, rules, details: all })));
      reportUse("EXCEL");
    } catch (error) {
      setProblem(messageOf(error));
    }
  };

  const counts = summary(result);
  const legend = [
    { kind: "consistent", name: "일치", count: counts.consistent },
    { kind: "error", name: "오류", count: counts.errors },
    { kind: "other", name: "그 밖의 지적", count: counts.others },
    { kind: "unverifiable", name: "검증 불가", count: counts.unverifiable },
  ].filter((item) => item.count > 0);
  const total = counts.compared.toLocaleString("en-US");
  const signedIn = Boolean(session?.logins);
  const canAnalyze = Boolean((info.canAnalyze || info.onAnalyze) && session?.modelReady);
  const unmatched = canAnalyze && canAdvise && guideOpen ? unmatchedOf(result) : null;

  return (
    <>
      <div className="wrap" style={{ paddingTop: 10 }}>
        <Link href={signedIn && info.rceptNo ? "/list" : "/"} className="back">
          <Chevron back />
          {signedIn && info.rceptNo ? "검증 목록" : "새 검증"}
        </Link>
        <div className="result-head">
          <div className="result-title">
            <h1>{info.company || reportName(result)}</h1>
            {info.company && <span>{reportName(result)}</span>}
            {info.rceptNo && (
              <small>
                접수번호 <span className="num">{info.rceptNo}</span>
              </small>
            )}
            {info.tag && <span className="chip">{info.tag}</span>}
            {result.model && <span className="chip">AI 분석 포함</span>}
          </div>
          <div className="result-actions">
            {canAnalyze && !unmatched && (
              <button type="button" className="ai-button" disabled={sending} onClick={analyze}>
                {info.analysisFailed ? "AI 분석 다시 실행" : "AI 분석하기"}
              </button>
            )}
            {info.onStop && (
              <button type="button" className="button" onClick={info.onStop}>
                분석 그만두기
              </button>
            )}
            <button
              type="button"
              className="button"
              onClick={save}
            >
              결과 내려받기
            </button>
          </div>
        </div>
        {problem && (
          <p role="alert" className="problem" style={{ marginTop: 8 }}>
            {problem}
          </p>
        )}
        {info.canAnalyze && session?.modelReady && <TestNotice className="result-note" />}
        {Boolean(result.modelUnasked) && (
          <p className="result-note">
            AI 분석은 결과를 바꿀 수 있는 항목부터 진행합니다. {result.modelUnasked}개 항목은 한 공시에서 분석하는 수를 넘어 분석하지 않았고, 검증
            불가로 표시됩니다.
          </p>
        )}
        {info.note && <p className="result-note">{info.note}</p>}
        {result.newYear && (
          <p className="result-note">
            {result.newYear} 사업연도 공시의 특성을 분석해 규칙에 반영하고 있습니다. 이 결과의 지적은 &lsquo;불일치 가능성&rsquo;까지만 표시됩니다.
          </p>
        )}
        {result.bodyProblem && <p className="result-note">{result.bodyProblem}</p>}
        <div className="bar" role="img" aria-label={`비교 ${total}건. ${legend.map((item) => `${item.name} ${item.count}`).join(", ")}`}>
          {barTicks(result).map((tick, index) => (
            <i key={index} className={`tick-${tick.kind}`} style={tick.kind === "unverifiable" ? { flexGrow: tick.size } : undefined} />
          ))}
        </div>
        <div className="legend">
          <span>
            비교 <b className="num">{total}</b>
          </span>
          {legend.map((item) => (
            <span key={item.kind}>
              <i className={`tick-${item.kind}`} />
              {item.name} <b className="num">{item.count.toLocaleString("en-US")}</b>
            </span>
          ))}
        </div>
        {unmatched && (
          <ResultAiGuide unmatched={unmatched} onStart={remember} onAsk={info.rceptNo ? undefined : () => setAsking(true)} onClose={() => setGuideOpen(false)} />
        )}
        <Tabs
          tabs={[
            { key: "issues", name: `지적사항 ${result.counts.issues}` },
            ...(result.matrix ? [{ key: "matrix" as const, name: "대조표" }] : []),
            { key: "unverifiable", name: `검증 불가 ${counts.unverifiable}` },
          ]}
          selected={tab}
          onSelect={(key: Tab) => {
            if (key !== tab && key !== "issues") reportUse(key === "matrix" ? "MATRIX" : "UNVERIFIABLE");
            router.push(address(key), { scroll: false });
          }}
        />
      </div>
      <main className="wrap result-body">
        {tab === "issues" && <Issues result={result} hrefOf={(id) => address(tab, id)} />}
        {tab === "matrix" && <Matrix key={result.detailsKey} result={result} details={details} hrefOf={(id) => address(tab, id)} />}
        {tab === "matrix" && Boolean(result.matched?.length) && (
          <div className="tape sheet matched-sheet">
            <Matched result={result} />
          </div>
        )}
        {tab === "unverifiable" && <Unverifiable result={result} details={details} />}
        {tab !== "unverifiable" && details.has && counts.consistent > 0 && (
          <Link href={`${address(tab)}${tab === "issues" ? "?" : "&"}list=${CONSISTENT}`} className="list-link" onClick={() => reportUse("CONSISTENT")}>
            <span>
              일치 <span className="num">{counts.consistent.toLocaleString("en-US")}</span>건 전체 보기
            </span>
            <Chevron />
          </Link>
        )}
        {!info.isExample && <ReportButton rceptNo={info.rceptNo} />}
      </main>
      {asking && (
        <LoginDialog next={info.rceptNo ? location.pathname : "/"} onLogin={remember} onClose={() => setAsking(false)}>
          <p>
            AI 분석은 로그인 후 이용할 수 있습니다.{" "}
            {info.rceptNo ? "분석 결과는 검증 목록에 저장됩니다." : "로그인하러 가면 이 결과가 사라지므로, 로그인한 뒤 파일을 다시 올려 주세요."}
          </p>
          {info.rceptNo && <TestNotice />}
        </LoginDialog>
      )}
    </>
  );
}

function Issues({ result, hrefOf }: { result: Result; hrefOf: (id: number) => string }) {
  return (
    <>
      <div className="tape sheet">
        {groupIssues(result.issues).map((group) => (
          <section key={group.name}>
            <h2 className="section-title">
              {group.name} <span className="num">{group.issues.length}</span>
            </h2>
            {group.issues.map((issue) => (
              <IssueRow key={issue.id} issue={issue} href={hrefOf(issue.id)} />
            ))}
          </section>
        ))}
        {result.issues.length === 0 && (
          <p className="nothing">{result.consistent.length > 0 ? "지적사항이 없습니다." : "비교할 수 있는 금액이 없어 판정하지 않았습니다. 이유는 검증 불가에 있습니다."}</p>
        )}
        {result.issues.length === 0 && result.consistent.length > 0 && (
          <>
            <h2 className="section-title">일치한 비교</h2>
            {result.consistent.map((row) => (
              <div key={row.rule} className="counts">
                <span>{ruleText(row.rule).name}</span>
                <b className="num">{row.count.toLocaleString("en-US")}</b>
              </div>
            ))}
          </>
        )}
        {!result.matrix && <Matched result={result} />}
      </div>
      <p className="fine">모든 서류에 똑같이 잘못 적힌 금액이나 검증 규칙에 없는 항목의 오류는 찾을 수 없습니다.</p>
    </>
  );
}

/** AI가 이름이 다른 두 줄을 이어 금액이 일치한 계정과목. */
function Matched({ result }: { result: Result }) {
  const matched = result.matched ?? [];
  if (matched.length === 0) return null;
  return (
    <>
      <h2 className="section-title">
        AI가 찾은 일치 항목 <span className="num">{matched.length}</span>
      </h2>
      {matched.map((row, index) => (
        <div key={index} className="matched">
          <b>{row.account}</b>
          <span>{row.target}</span>
          <small>{[ruleText(row.rule).name, [row.scope, row.statement].filter(Boolean).join(" ")].join(", ")}</small>
        </div>
      ))}
      <p className="matched-note">{MATCHED_NOTE}.</p>
    </>
  );
}

function IssueRow({ issue, href }: { issue: Issue; href: string }) {
  const view = describeIssue(issue);
  const long = Math.max(view.reported.length, view.computed.length) > 14;
  return (
    <Link href={href} className={long ? "issue issue-long" : "issue"}>
      <span className="verdict">
        <span className={VERDICT_CLASS[issue.verdict]}>{issue.verdict}</span>
      </span>
      <span>
        <b>{view.name}</b>
        <small>{[ruleText(issue.rule).name, view.where].join(", ")}</small>
      </span>
      <span className="amount side num">
        <small>{view.sides[0]}</small>
        {view.reported}
      </span>
      <span className="amount side num">
        <small>{view.sides[1]}</small>
        {view.computed}
      </span>
      <span className="amount">
        {!view.expression && <small>차이({view.unit})</small>}
        <b className="num">{view.difference}</b>
      </span>
      <Chevron dim />
    </Link>
  );
}

function Consistent({ details, count, place, back }: { details: DetailsState; count: number; place: string; back: { name: string; href: string } }) {
  useEffect(() => {
    window.scrollTo(0, 0);
  }, []);
  return (
    <main className="wrap" style={{ paddingTop: 12, paddingBottom: 48 }}>
      <Link href={back.href} className="back">
        <Chevron back />
        {back.name}
      </Link>
      <h1 className="page-title">
        일치 <span className="num">{count.toLocaleString("en-US")}</span>
      </h1>
      <p className="muted">{place}</p>
      {details.data ? <ConsistentList details={details.data} /> : <Loading details={details} />}
    </main>
  );
}

const FIRST_UNVERIFIABLE = 20;

function Unverifiable({ result, details }: { result: Result; details: DetailsState }) {
  const unused = unusedRules(result);
  return (
    <div className="tape sheet">
      <h2 className="section-title">사유별</h2>
      {result.unverifiable.length === 0 && <p className="empty">검증하지 못한 항목이 없습니다.</p>}
      {result.unverifiable.map((row) => (
        <details key={`${row.rule} ${row.reason}`} className="reason">
          <summary>
            <span>
              {row.reason}
              <small>{ruleText(row.rule).name}</small>
            </span>
            <b className="num">{formatAmount(String(row.count))}</b>
            <Chevron dim />
          </summary>
          <div className="sub">
            {details.has ? (
              details.data ? (
                <ItemList
                  first={FIRST_UNVERIFIABLE}
                  items={details.data.items.filter((item) => item.verdict === "검증 불가" && item.rule === row.rule && item.reason === row.reason)}
                />
              ) : (
                <Loading details={details} />
              )
            ) : (
              <p>
                {row.items.join(", ")}
                {row.count > row.items.length && ` 외 ${row.count - row.items.length}건`}
              </p>
            )}
          </div>
        </details>
      ))}
      {unused.length > 0 && (
        <>
          <h2 className="section-title" style={{ paddingTop: 34 }}>
            적용하지 않은 규칙
          </h2>
          {unused.map((name) => (
            <div key={name} className="counts">
              <span>{name}</span>
              <span className="v v-n">미적용</span>
            </div>
          ))}
        </>
      )}
    </div>
  );
}

function download(name: string, file: Uint8Array<ArrayBuffer>) {
  const url = URL.createObjectURL(new Blob([file], { type: XLSX_TYPE }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name.replace(/[\\/:*?"<>|\s]+/g, "_");
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
