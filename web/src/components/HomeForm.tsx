"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useState } from "react";
import { call, type Company, type Filing, messageOf, REPORT_NAMES, type ReportType, type Target, type VerificationPage } from "@/lib/api";
import { saveIntent } from "@/lib/intent";
import type { Result } from "@/lib/result";
import { keepUploaded } from "@/lib/uploaded";
import { useGet } from "@/lib/useGet";
import { CompanyInput } from "./CompanyInput";
import { useSession } from "./SessionProvider";
import { Tabs } from "./Tabs";

type Tab = "one" | "many" | "file";
type Mode = "company" | "number";

const EXAMPLE_NAME = "으라차차전자";
const EXAMPLE_NUMBER = "20260399000001";
const SAMSUNG = "20260310002820";
const FIRST_YEAR = 2011;
const MAX_LINES = 50;
const MAX_FILES = 2;
const MAX_BYTES = 30 * 1024 * 1024;

/** counts는 가상 회사 예시의 결과다. */
export function HomeForm({ thisYear, counts }: { thisYear: number; counts: { issues: number; errors: number } }) {
  const [tab, setTab] = useState<Tab>(useSearchParams().get("tab") === "many" ? "many" : "one");
  return (
    <div className="receipt">
      <div className="slot" />
      <div className="tape request">
        <Tabs
          tabs={[
            { key: "one", name: "공시 조회" },
            { key: "many", name: "여러 건" },
            { key: "file", name: "공시 전 파일" },
          ]}
          selected={tab}
          onSelect={setTab}
        />
        {tab === "one" && <One thisYear={thisYear} counts={counts} />}
        {tab === "many" && <Many thisYear={thisYear} />}
        {tab === "file" && <File />}
      </div>
    </div>
  );
}

function Modes({ mode, onSelect }: { mode: Mode; onSelect: (mode: Mode) => void }) {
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
function usePeriod(thisYear: number) {
  const { session } = useSession();
  const reports = session?.reports ?? ["ANNUAL"];
  const [year, setYear] = useState(thisYear - 1);
  const [report, setReport] = useState<ReportType>("ANNUAL");
  // 올해 사업보고서는 내년에 나온다.
  const last = report === "ANNUAL" ? thisYear - 1 : thisYear;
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
  return { year: Math.min(year, last), report, fields };
}

function One({ thisYear, counts }: { thisYear: number; counts: { issues: number; errors: number } }) {
  const router = useRouter();
  const { session } = useSession();
  const [mode, setMode] = useState<Mode>("company");
  const [name, setName] = useState("");
  const [company, setCompany] = useState<Company | null>(null);
  const [number, setNumber] = useState("");
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const { year, report, fields } = usePeriod(thisYear);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const text = mode === "company" ? name.trim() : number;
    if (!text || text === EXAMPLE_NAME || text === EXAMPLE_NUMBER) return router.push("/example");
    if (mode === "number" && text.length !== 14) return setProblem("접수번호 14자리를 입력해 주세요.");
    const target: Target = mode === "number" ? { rceptNo: text } : { company: text, corpCode: company?.corpCode, year, report };
    const withModel = Boolean(session?.logins && session.modelReady);
    setSending(true);
    setProblem("");
    try {
      const { id } = await call<{ id: string }>("/api/verifications", { method: "POST", body: { ...target, withModel } });
      router.push(`/results/${id}`);
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };

  return (
    <form className="form" onSubmit={submit}>
      <Modes
        mode={mode}
        onSelect={(next) => {
          setMode(next);
          setProblem("");
        }}
      />
      {mode === "company" ? (
        <>
          <CompanyInput
            value={name}
            placeholder={EXAMPLE_NAME}
            onChange={(text, chosen) => {
              setName(text);
              setCompany(chosen);
              setProblem("");
            }}
          />
          {fields(!name)}
        </>
      ) : (
        <label className="field">
          접수번호
          <input
            className="num big"
            inputMode="numeric"
            maxLength={14}
            autoComplete="off"
            value={number}
            placeholder={EXAMPLE_NUMBER}
            onChange={(e) => {
              setNumber(e.target.value.replace(/\D/g, ""));
              setProblem("");
            }}
          />
        </label>
      )}
      <button type="submit" className="primary" disabled={sending}>
        검증하기
      </button>
      {problem && (
        <p role="alert" className="problem">
          {problem}
        </p>
      )}
      {session?.logins ? <Recent /> : <Examples counts={counts} />}
    </form>
  );
}

function Examples({ counts }: { counts: { issues: number; errors: number } }) {
  const { data: samsung } = useGet<Filing>(`/api/filings/${SAMSUNG}`);
  return (
    <div className="recent">
      <div className="recent-head">
        <h2>검증 결과 예시</h2>
      </div>
      <Link href="/example" className="recent-row">
        <b>{EXAMPLE_NAME}</b>
        <span>
          지적사항 <b className="num">{counts.issues}</b>
        </span>
        <small>가상 회사, 2025 사업보고서</small>
        <small>오류 {counts.errors}</small>
      </Link>
      {samsung && (
        <Link href={`/filings/${SAMSUNG}`} className="recent-row">
          <b>{samsung.company}</b>
          <span>
            지적사항 <b className="num">{samsung.issues}</b>
          </span>
          <small>2025 사업보고서</small>
          <small>검증 불가 {samsung.unverifiable}</small>
        </Link>
      )}
    </div>
  );
}

function Recent() {
  const { data } = useGet<VerificationPage>("/api/verifications?status=DONE");
  if (!data?.items.length) return null;
  return (
    <div className="recent">
      <div className="recent-head">
        <h2>최근 검증</h2>
        <Link href="/list">전체 보기</Link>
      </div>
      {data.items.slice(0, 3).map((item) => (
        <Link key={item.id} href={`/results/${item.id}`} className="recent-row">
          <b>{item.company}</b>
          <span>
            지적사항 <b className="num">{item.issues}</b>
          </span>
          <small>{item.title}</small>
          <small>{item.errors ? `오류 ${item.errors}` : `검증 불가 ${item.unverifiable}`}</small>
        </Link>
      ))}
    </div>
  );
}

function Many({ thisYear }: { thisYear: number }) {
  const router = useRouter();
  const { session } = useSession();
  const [mode, setMode] = useState<Mode>("company");
  const [names, setNames] = useState("");
  const [numbers, setNumbers] = useState("");
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const { year, report, fields } = usePeriod(thisYear);
  const lines = [...new Set((mode === "company" ? names : numbers).split("\n").map((line) => line.trim()).filter(Boolean))];

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (lines.length > MAX_LINES) return setProblem(`한 번에 ${MAX_LINES}건씩 등록할 수 있습니다.`);
    const wrong = mode === "number" && lines.find((line) => line.length !== 14);
    if (wrong) return setProblem(`접수번호 14자리를 입력해 주세요: ${wrong}`);
    const withModel = Boolean(session?.modelReady);
    const targets = lines.map((line): Target => (mode === "number" ? { rceptNo: line, withModel } : { company: line, year, report, withModel }));
    if (!session?.logins) {
      saveIntent({ kind: "batch", targets });
      return router.push("/login?next=/list");
    }
    setSending(true);
    setProblem("");
    try {
      await call("/api/verifications/batch", { method: "POST", body: { targets } });
      router.push("/list");
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };

  return (
    <form className="form" onSubmit={submit}>
      <Modes
        mode={mode}
        onSelect={(next) => {
          setMode(next);
          setProblem("");
        }}
      />
      {mode === "company" ? (
        <label className="field">
          회사명 (한 줄에 하나)
          <textarea rows={5} value={names} placeholder={"삼성전자\nSK하이닉스\n현대자동차"} onChange={(e) => setNames(e.target.value)} />
        </label>
      ) : (
        <label className="field">
          접수번호 (한 줄에 하나)
          <textarea
            className="num"
            rows={5}
            inputMode="numeric"
            value={numbers}
            placeholder={SAMSUNG}
            onChange={(e) => setNumbers(e.target.value.replace(/[^\d\n]/g, ""))}
          />
        </label>
      )}
      {mode === "company" && fields(!names)}
      <button type="submit" className="primary" disabled={!lines.length || sending}>
        <span className="num">{lines.length}</span>건 검증하기
      </button>
      {problem && (
        <p role="alert" className="problem">
          {problem}
        </p>
      )}
    </form>
  );
}

function File() {
  const router = useRouter();
  const [files, setFiles] = useState<globalThis.File[]>([]);
  const [over, setOver] = useState(false);
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);

  const choose = (chosen: FileList | null) => {
    setOver(false);
    setProblem("");
    if (chosen?.length) setFiles([...chosen]);
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!files.length) return setProblem("파일을 선택해 주세요.");
    if (files.length > MAX_FILES) return setProblem("XBRL 파일과 DART 원본 XML 파일을 하나씩 선택해 주세요.");
    if (files.some((file) => file.size > MAX_BYTES)) return setProblem("파일은 하나에 30MB보다 작아야 합니다.");
    const form = new FormData();
    for (const file of files) form.append("file", file);
    setSending(true);
    setProblem("");
    try {
      keepUploaded(await call<Result>("/api/uploads", { method: "POST", body: form }));
      router.push("/file");
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };

  return (
    <form className="form" onSubmit={submit}>
      <p style={{ wordBreak: "keep-all" }}>아직 DART에 제출하지 않은 공시 파일을 미리 검증합니다.</p>
      <label
        className={over ? "drop drop-over" : "drop"}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          choose(event.dataTransfer.files);
        }}
      >
        {files.length ? files.map((file) => <b key={file.name}>{file.name}</b>) : <b>파일 선택</b>}
        <span>또는 여기에 끌어다 놓기</span>
        <input type="file" className="sr" multiple accept=".zip,.xlsx,.dsd" onChange={(event) => choose(event.target.files)} />
      </label>
      <dl className="facts">
        <dt>지원 형식</dt>
        <dd>XBRL(zip), 정보보호 공시(xlsx). XBRL에 DART 원본 XML(zip)을 함께 올리면 본문, 주석, 감사보고서도 비교.</dd>
        <dt>검증 방식</dt>
        <dd>규칙과 계산으로만 검증. AI 분석 제외.</dd>
        <dt>검증 결과</dt>
        <dd>목록에 저장하지 않음. 필요하면 결과 화면에서 내려받기.</dd>
        <dt>파일 처리</dt>
        <dd>
          <b>검증 후 즉시 삭제.</b> 로그에 남기지 않고 AI에 보내지 않음.
        </dd>
      </dl>
      <button type="submit" className="primary" disabled={sending}>
        {sending ? "검증 중" : "검증하기"}
      </button>
      {problem && (
        <p role="alert" className="problem">
          <span className="v v-n">검증 불가</span> {problem}
        </p>
      )}
    </form>
  );
}
