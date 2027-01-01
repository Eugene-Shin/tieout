"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Filing, VerificationPage } from "@/lib/api";
import { keepUploaded } from "@/lib/uploaded";
import { useGet } from "@/lib/useGet";
import type { Years } from "@/lib/years";
import { FileForm } from "./FileForm";
import { OngoingFile } from "./OngoingFile";
import { EXAMPLE_NAME, RequestForm } from "./RequestForm";
import { useSession } from "./SessionProvider";
import { Tabs } from "./Tabs";

type Tab = "filing" | "file";

const SAMSUNG = "20260310002820";

/** counts는 가상 회사 예시의 결과다. */
export function HomeForm({ years, counts }: { years: Years; counts: { issues: number; errors: number } }) {
  const router = useRouter();
  const { session } = useSession();
  const [tab, setTab] = useState<Tab>("filing");
  return (
    <div className="receipt">
      <div className="slot" />
      <div className="tape request">
        <Tabs
          tabs={[
            { key: "filing", name: "공시 조회" },
            { key: "file", name: "공시 전 파일" },
          ]}
          selected={tab}
          onSelect={setTab}
        />
        <OngoingFile />
        {tab === "filing" && (
          <>
            <RequestForm years={years} />
            {session?.logins ? <Recent /> : <Examples counts={counts} />}
          </>
        )}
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
