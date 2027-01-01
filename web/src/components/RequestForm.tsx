"use client";

import { useRouter } from "next/navigation";
import { type ClipboardEvent, type FormEvent, useEffect, useId, useRef, useState } from "react";
import { call, type Company, type Match, messageOf, type Target } from "@/lib/api";
import { saveIntent, takeIntent } from "@/lib/intent";
import { keepRegistered } from "@/lib/registered";
import { reportUse } from "@/lib/uses";
import type { Years } from "@/lib/years";
import { CompanyInput } from "./CompanyInput";
import { Cross, Plus } from "./icons";
import { LoginDialog } from "./LoginDialog";
import { type Mode, Modes, usePeriod } from "./RequestFields";
import { useSession } from "./SessionProvider";
import { TestNotice } from "./TestNotice";

export const EXAMPLE_NAME = "으라차차전자";
const EXAMPLE_NUMBER = "20260399000001";
const NUMBER_LENGTH = 14;
/** 서버(VerificationController)가 한 번에 받는 수. */
const MAX_LINES = 50;
const MAX_TEXT = 100;
const NO_LOGIN = "지금은 로그인을 이용할 수 없어 한 건씩만 검증할 수 있습니다.";

/** 적는 줄 하나. problem은 고쳐야 하는 까닭이고 candidates는 그 자리에 적으려던 것으로 보이는 회사다. */
interface Line {
  key: number;
  text: string;
  company: Company | null;
  problem: string;
  candidates: Company[];
}

let lastKey = 0;
const newLine = (text = "", company: Company | null = null): Line => ({ key: ++lastKey, text, company, problem: "", candidates: [] });
const digits = (text: string) => text.replace(/\D/g, "").slice(0, MAX_TEXT);
const tooMany = (left: number) => (left > 0 ? `한 번에 ${MAX_LINES}건까지 등록할 수 있어 ${left}건은 넣지 않았습니다.` : "");
const isWritten = (line: Line) => line.text.trim() !== "";

function problemOf(text: string, { company, candidates }: Match): string {
  if (company) return "";
  if (!candidates.length) return "찾을 수 없습니다. 회사명을 고치거나 종목코드로 적어 주세요.";
  if (candidates.some((candidate) => candidate.name === text)) return "이름이 같은 회사가 여러 곳입니다. 하나를 골라 주세요.";
  return "찾을 수 없습니다. 이 회사를 찾으시나요?";
}

/** 회사나 접수번호를 한 줄에 하나씩 적어 검증을 요청한다. 두 건부터는 로그인해야 한다. */
export function RequestForm({ years }: { years: Years }) {
  const router = useRouter();
  const { session, unavailable } = useSession();
  const signedIn = Boolean(session?.logins);
  const isKnown = Boolean(session) || unavailable;
  const canLogIn = Boolean(session?.providers.length);
  const id = useId();
  const [mode, setMode] = useState<Mode>("company");
  const [all, setAll] = useState<Record<Mode, Line[]>>(() => ({ company: [newLine()], number: [newLine()] }));
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  /** 로그인해야 이어 갈 수 있는 줄. 있으면 로그인할지 묻는다. */
  const [asking, setAsking] = useState<{ lines: Line[]; left: number } | null>(null);
  const { year, report, fields, setYear, setReport } = usePeriod(years);
  const wanted = useRef<number | null>(null);
  const lines = all[mode];
  const written = lines.filter(isWritten);
  const setLines = (next: Line[], of: Mode = mode) => setAll((now) => ({ ...now, [of]: next }));

  // 줄을 더하거나 지운 뒤, 고칠 줄이 있을 때 그 칸으로 간다. 보내는 동안에는 칸이 막혀 있다.
  useEffect(() => {
    if (wanted.current === null || sending) return;
    document.getElementById(`${id}-${wanted.current}`)?.focus();
    wanted.current = null;
  });

  // 로그인하러 가기 전에 적던 것을 다시 보인다. 로그인했으면 더 적을 줄을 연다.
  useEffect(() => {
    if (!session) return;
    const restore = () => {
      const kept = takeIntent("batch");
      if (!kept) return;
      const restored = kept.lines.map((line) => newLine(line.text, line.company));
      const next = !restored.length || (signedIn && restored.length < MAX_LINES) ? [...restored, newLine()] : restored;
      setMode(kept.mode);
      setAll((now) => ({ ...now, [kept.mode]: next }));
      setYear(kept.year);
      setReport(kept.report);
      setProblem(tooMany(kept.left));
      if (signedIn) wanted.current = next.at(-1)!.key;
    };
    restore();
  }, [session, signedIn, setYear, setReport]);

  const askLogin = (next: Line[], left = 0) => {
    if (!canLogIn) return setProblem(NO_LOGIN);
    setAsking({ lines: next.filter(isWritten), left });
  };
  const remember = () =>
    asking && saveIntent({ kind: "batch", mode, lines: asking.lines.map(({ text, company }) => ({ text, company })), left: asking.left, year, report });

  const write = (line: Line, text: string, company: Company | null) => {
    setLines(lines.map((one) => (one === line ? { ...one, text, company, problem: "", candidates: [] } : one)));
    setProblem("");
  };

  const add = () => {
    if (!signedIn) return askLogin(lines);
    const line = newLine();
    wanted.current = line.key;
    setLines([...lines, line]);
  };

  const remove = (line: Line) => {
    const index = lines.indexOf(line);
    const next = lines.filter((one) => one !== line);
    wanted.current = next[Math.min(index, next.length - 1)]!.key;
    setLines(next);
    setProblem("");
  };

  /** 여러 줄을 붙여 넣으면 줄마다 나눈다. 표에서 복사했으면 첫 칸만 쓴다. */
  const paste = (event: ClipboardEvent, line: Line) => {
    const texts = event.clipboardData
      .getData("text")
      .split(/\r\n|\r|\n/)
      .map((row) => (mode === "number" ? digits(row.trim().split("\t")[0]!) : row.trim().split("\t")[0]!.trim().slice(0, MAX_TEXT)))
      .filter(Boolean);
    if (texts.length < 2) return;
    event.preventDefault();
    if (isKnown && !signedIn && !canLogIn) {
      write(line, texts[0]!, null);
      return setProblem(NO_LOGIN);
    }
    const others = lines.filter((one) => one !== line || isWritten(one));
    const already = new Set(others.map((one) => one.text.trim()));
    const fresh = [...new Set(texts)].filter((text) => !already.has(text));
    const index = lines.indexOf(line) + (isWritten(line) ? 1 : 0);
    const next = [...lines.slice(0, index), ...fresh.map((text) => newLine(text)), ...lines.slice(lines.indexOf(line) + 1)];
    // 빈 줄은 붙여 넣은 줄에 자리를 내준다.
    const room = next.filter(isWritten);
    if (isKnown && !signedIn && room.length > 1) {
      // 로그인하지 않고 닫아도 한 건은 남긴다.
      if (!isWritten(line)) write(line, texts[0]!, null);
      return askLogin(room.slice(0, MAX_LINES), room.length - MAX_LINES);
    }
    setLines(room.slice(0, MAX_LINES));
    setProblem(tooMany(room.length - MAX_LINES));
  };

  /** 줄마다 확인한다. 고칠 줄이 있으면 알리고 null을 돌려준다. */
  const check = async (): Promise<Line[] | null> => {
    let checked: Line[];
    if (mode === "number") {
      checked = written.map((line) => ({
        ...line,
        problem: line.text.length === NUMBER_LENGTH ? "" : `접수번호는 ${NUMBER_LENGTH}자리입니다. 지금 ${line.text.length}자리입니다.`,
      }));
    } else {
      const unknown = written.filter((line) => !line.company);
      const names = unknown.map((line) => line.text.trim());
      const found = names.length ? await call<Match[]>("/api/companies/check", { method: "POST", body: { names } }) : [];
      const matches = new Map(unknown.map((line, index) => [line.key, found[index]!]));
      checked = written.map((line) => {
        const match = matches.get(line.key);
        if (!match) return line;
        const { company, candidates } = match;
        return { ...line, text: company?.name ?? line.text, company, candidates, problem: problemOf(line.text.trim(), match) };
      });
    }
    const wrong = checked.filter((line) => line.problem);
    if (!wrong.length) return checked;
    const byKey = new Map(checked.map((line) => [line.key, line]));
    setLines(lines.map((line) => byKey.get(line.key) ?? line));
    wanted.current = wrong[0]!.key;
    if (written.length > 1) setProblem(`${written.length}건 중 ${wrong.length}건을 고쳐 주세요. 모두 맞아야 검증을 시작합니다.`);
    return null;
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const only = written.length === 1 ? written[0]!.text.trim() : "";
    if (!written.length || only === EXAMPLE_NAME || only === EXAMPLE_NUMBER) return router.push("/example");
    if (written.length > 1 && !signedIn) return askLogin(lines);
    const withModel = Boolean(signedIn && session?.modelReady);
    setSending(true);
    setProblem("");
    try {
      const checked = await check();
      if (!checked) return setSending(false);
      // 같은 회사를 다르게 적은 줄은 한 건으로 합친다.
      const targets = [
        ...new Map(
          checked.map(({ text, company }): [string, Target] =>
            company ? [company.corpCode, { company: company.name, corpCode: company.corpCode, year, report, withModel }] : [text, { rceptNo: text, withModel }],
          ),
        ).values(),
      ];
      if (targets.length === 1) {
        const { id } = await call<{ id: string }>("/api/verifications", { method: "POST", body: targets[0]! });
        return router.push(`/results/${id}`);
      }
      await call("/api/verifications/batch", { method: "POST", body: { targets } });
      keepRegistered({ lines: checked.length, added: targets.length });
      router.push("/list");
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };

  const label = mode === "company" ? "회사명" : "접수번호";
  const adding = mode === "company" ? "회사 추가" : "접수번호 추가";
  const many = lines.length > 1;
  return (
    <form className="form" onSubmit={submit}>
      <fieldset className="plain" disabled={sending}>
        <Modes
          mode={mode}
          onSelect={(next) => {
            setMode(next);
            setProblem("");
          }}
        />
        <span className="lines-label" aria-hidden="true">
          {mode === "company" ? "회사명 또는 종목코드" : label}
        </span>
        <div>
          <ul className="request-lines">
            {lines.map((line, index) => {
              const name = index ? `${label} ${index + 1}` : label;
              const input = {
                id: `${id}-${line.key}`,
                "aria-label": name,
                value: line.text,
                className: `${many ? "" : "big"}${mode === "number" ? " num" : ""}`,
                placeholder: index ? undefined : mode === "company" ? EXAMPLE_NAME : EXAMPLE_NUMBER,
                "aria-invalid": Boolean(line.problem),
                "aria-describedby": line.problem ? `${id}-${line.key}-problem` : undefined,
                onPaste: (event: ClipboardEvent) => paste(event, line),
              };
              return (
                <li key={line.key} className="request-line">
                  {mode === "company" ? (
                    <CompanyInput {...input} onChange={(text, company) => write(line, text, company)} />
                  ) : (
                    <div className="field">
                      <input {...input} inputMode="numeric" autoComplete="off" onChange={(event) => write(line, digits(event.target.value), null)} />
                    </div>
                  )}
                  {many && (
                    <button type="button" className="step-button" aria-label={`${name} 지우기`} onClick={() => remove(line)}>
                      <Cross />
                    </button>
                  )}
                  {line.problem && (
                    <div className="line-problem">
                      <p id={`${id}-${line.key}-problem`} role={many ? undefined : "alert"}>
                        {line.problem}
                      </p>
                      {line.candidates.length > 0 && (
                        <div>
                          {line.candidates.map((company) => (
                            <button
                              key={company.corpCode}
                              type="button"
                              onClick={() => {
                                write(line, company.name, company);
                                reportUse("SUGGESTION");
                                wanted.current = line.key;
                              }}
                            >
                              {company.name} <span className="num">{company.stockCode}</span>
                              {company.delisted && <small> 상장폐지</small>}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                  {index === lines.length - 1 && lines.length < MAX_LINES && (
                    <button type="button" className="add" aria-label={adding} title={adding} disabled={!isKnown} onClick={add}>
                      <Plus />
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
        {mode === "company" && fields(!written.length)}
      </fieldset>
      <TestNotice />
      <button type="submit" className="primary" disabled={sending || (written.length > 1 && !isKnown)}>
        {written.length > 1 && (
          <>
            <span className="num">{written.length}</span>건{" "}
          </>
        )}
        검증하기
      </button>
      {problem && (
        <p role="alert" className="problem">
          {problem}
        </p>
      )}
      {asking && (
        <LoginDialog next="/" onLogin={remember} onClose={() => setAsking(null)}>
          <p>여러 건을 한 번에 검증하려면 로그인해 주세요.{asking.lines.length > 0 && " 입력한 내용은 로그인한 뒤에도 남아 있습니다."}</p>
        </LoginDialog>
      )}
    </form>
  );
}
