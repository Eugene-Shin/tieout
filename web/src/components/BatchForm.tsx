"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";
import { call, type Company, type Match, messageOf, type ReportType, type Target } from "@/lib/api";
import { saveIntent, takeIntent } from "@/lib/intent";
import { keepRegistered } from "@/lib/registered";
import { type Mode, Modes, usePeriod } from "./RequestFields";
import { useSession } from "./SessionProvider";
import { TestNotice } from "./TestNotice";

const MAX_LINES = 50;
const EXAMPLE_NUMBER = "20260310002820";

/** 적은 줄 하나. */
interface Line {
  text: string;
  company: Company | null;
  candidates: Company[];
  /** 회사를 고르거나 고쳐 적어야 하는 줄인지. 고른 뒤에도 다시 고를 수 있게 남겨 둔다. */
  asks: boolean;
}

const linesOf = (text: string) => [...new Set(text.split("\n").map((line) => line.trim()).filter(Boolean))];
const isReady = (mode: Mode, line: Line) => (mode === "company" ? line.company !== null : !line.asks);

async function check(mode: Mode, texts: string[]): Promise<Line[]> {
  if (mode === "number") return texts.map((text) => ({ text, company: null, candidates: [], asks: text.length !== 14 }));
  const found = await call<Match[]>("/api/companies/check", { method: "POST", body: { names: texts } });
  return found.map((match, index) => ({ ...match, text: texts[index]!, asks: !match.company }));
}

/** 여러 건을 등록한다. 줄마다 어느 회사인지 먼저 확인하고, 모두 확인되면 바로 등록한다. */
export function BatchForm({ thisYear }: { thisYear: number }) {
  const router = useRouter();
  const { session, unavailable } = useSession();
  const signedIn = Boolean(session?.logins);
  const withModel = Boolean(session?.modelReady);
  const [mode, setMode] = useState<Mode>("company");
  const [names, setNames] = useState("");
  const [numbers, setNumbers] = useState("");
  const [checked, setChecked] = useState<Line[] | null>(null);
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const { year, report, fields, setYear, setReport } = usePeriod(thisYear);
  const texts = linesOf(mode === "company" ? names : numbers);

  const register = useCallback(
    async (mode: Mode, lines: Line[], year: number, report: ReportType) => {
      const ready = lines.filter((line) => isReady(mode, line));
      const targets = ready.map(
        ({ text, company }): Target =>
          company ? { company: company.name, corpCode: company.corpCode, year, report, withModel } : { rceptNo: text, withModel },
      );
      await call("/api/verifications/batch", { method: "POST", body: { targets } });
      keepRegistered({ lines: lines.length, added: countOf(ready), left: lines.filter((line) => !ready.includes(line)).map((line) => line.text) });
      router.push("/list");
    },
    [router, withModel],
  );

  const start = useCallback(
    async (mode: Mode, texts: string[], year: number, report: ReportType) => {
      setSending(true);
      setProblem("");
      try {
        const lines = await check(mode, texts);
        if (lines.every((line) => !line.asks)) return await register(mode, lines, year, report);
        setChecked(lines);
      } catch (error) {
        setProblem(messageOf(error));
      }
      setSending(false);
    },
    [register],
  );

  // 로그인하기 전에 적던 것을 이어서 확인한다.
  useEffect(() => {
    if (!signedIn) return;
    const resume = async () => {
      const kept = takeIntent("batch");
      if (!kept) return;
      setMode(kept.mode);
      (kept.mode === "company" ? setNames : setNumbers)(kept.text);
      setYear(kept.year);
      setReport(kept.report);
      await start(kept.mode, linesOf(kept.text), kept.year, kept.report);
    };
    void resume();
  }, [signedIn, start, setYear, setReport]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (texts.length > MAX_LINES) return setProblem(`한 번에 ${MAX_LINES}건씩 등록할 수 있습니다.`);
    if (!signedIn) {
      saveIntent({ kind: "batch", mode, text: texts.join("\n"), year, report });
      return router.push(`/login?next=${encodeURIComponent("/?tab=many")}`);
    }
    if (!checked) return start(mode, texts, year, report);
    setSending(true);
    setProblem("");
    try {
      await register(mode, checked, year, report);
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };
  const edited = () => {
    setChecked(null);
    setProblem("");
  };
  const count = checked ? countOf(checked.filter((line) => isReady(mode, line))) : texts.length;

  return (
    <form className="form" onSubmit={submit}>
      <fieldset className="plain" disabled={sending}>
        <Modes
          mode={mode}
          onSelect={(next) => {
            setMode(next);
            edited();
          }}
        />
        {mode === "company" ? (
          <label className="field">
            회사명 또는 종목코드 (한 줄에 하나)
            <textarea
              rows={5}
              value={names}
              placeholder={"삼성전자\nSK하이닉스\n005380"}
              onChange={(e) => {
                setNames(e.target.value);
                edited();
              }}
            />
          </label>
        ) : (
          <label className="field">
            접수번호 (한 줄에 하나)
            <textarea
              className="num"
              rows={5}
              inputMode="numeric"
              value={numbers}
              placeholder={EXAMPLE_NUMBER}
              onChange={(e) => {
                setNumbers(e.target.value.replace(/[^\d\n]/g, ""));
                edited();
              }}
            />
          </label>
        )}
        {checked && (
          <Review
            mode={mode}
            lines={checked}
            onChoose={(chosen, company) => setChecked(checked.map((line) => (line === chosen ? { ...line, company } : line)))}
          />
        )}
        {mode === "company" && fields(!names)}
      </fieldset>
      <TestNotice />
      <button type="submit" className="primary" disabled={!count || sending || !(session || unavailable)}>
        {checked && "확인된 "}
        <span className="num">{count}</span>건 검증하기
      </button>
      {problem && (
        <p role="alert" className="problem">
          {problem}
        </p>
      )}
    </form>
  );
}

/** 같은 회사를 다르게 적은 줄은 서버가 한 건으로 합친다. */
const countOf = (ready: Line[]) => new Set(ready.map((line) => line.company?.corpCode ?? line.text)).size;

function Review({ mode, lines, onChoose }: { mode: Mode; lines: Line[]; onChoose: (line: Line, company: Company) => void }) {
  const ready = lines.filter((line) => isReady(mode, line));
  const merged = ready.length - countOf(ready);
  return (
    <div className="review">
      <p role="status">
        <b>
          {lines.length}건 중 {ready.length}건 확인, {lines.length - ready.length}건 확인 필요
        </b>
        <small>
          확인하지 않은 줄은 등록하지 않습니다.
          {mode === "company" && " 찾는 회사가 없으면 이름을 더 자세히 적거나 종목코드로 입력해 주세요."}
          {merged > 0 && " 같은 회사를 적은 줄은 한 건으로 합칩니다."}
        </small>
      </p>
      {lines
        .filter((line) => line.asks)
        .map((line) =>
          line.candidates.length ? (
            <fieldset key={line.text}>
              <legend>{line.text}</legend>
              {line.candidates.map((company) => (
                <label key={company.corpCode}>
                  <input
                    type="radio"
                    name={`review-${line.text}`}
                    checked={line.company?.corpCode === company.corpCode}
                    onChange={() => onChoose(line, company)}
                  />
                  <span>
                    {company.name}
                    {company.delisted && <small> 상장폐지</small>}
                  </span>
                  <span className="num">{company.stockCode}</span>
                </label>
              ))}
            </fieldset>
          ) : (
            <div key={line.text} className="review-none">
              <b className={mode === "number" ? "num" : undefined}>{line.text}</b>
              <small>
                {mode === "number"
                  ? `접수번호는 14자리입니다. 지금 ${line.text.length}자리입니다.`
                  : "상장사 목록에서 찾을 수 없습니다."}
              </small>
            </div>
          ),
        )}
    </div>
  );
}
