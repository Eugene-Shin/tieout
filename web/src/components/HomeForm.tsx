"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useState } from "react";
import { call, type Company, type Filing, messageOf, type Target, type VerificationPage } from "@/lib/api";
import { keepUploaded } from "@/lib/uploaded";
import { useGet } from "@/lib/useGet";
import { BatchForm } from "./BatchForm";
import { CompanyInput } from "./CompanyInput";
import { FileForm } from "./FileForm";
import { OngoingFile } from "./OngoingFile";
import { type Mode, Modes, usePeriod } from "./RequestFields";
import { useSession } from "./SessionProvider";
import { Tabs } from "./Tabs";
import { TestNotice } from "./TestNotice";

type Tab = "one" | "many" | "file";

const EXAMPLE_NAME = "으라차차전자";
const EXAMPLE_NUMBER = "20260399000001";
const SAMSUNG = "20260310002820";

/** counts는 가상 회사 예시의 결과다. */
export function HomeForm({ thisYear, counts }: { thisYear: number; counts: { issues: number; errors: number } }) {
  const router = useRouter();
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
        <OngoingFile />
        {tab === "one" && <One thisYear={thisYear} counts={counts} />}
        {tab === "many" && <BatchForm thisYear={thisYear} />}
        {tab === "file" && <FileForm path="/api/uploads" offersModel onDone={(result, files) => {
          keepUploaded({ result, files });
          router.push("/file");
        }}>
          <p style={{ wordBreak: "keep-all" }}>아직 DART에 제출하지 않은 공시 파일을 미리 검증합니다.</p>
        </FileForm>}
      </div>
    </div>
  );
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
      <TestNotice />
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
