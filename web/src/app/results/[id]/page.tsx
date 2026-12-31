"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Missing } from "@/components/Missing";
import { ResultView } from "@/components/ResultView";
import { type Verification } from "@/lib/api";
import type { Result } from "@/lib/result";
import { useGet } from "@/lib/useGet";
import { CODE_ONLY, dateText, modelProgress, stepOf, VERIFY_STEPS } from "@/lib/view";

const finished = (item: Verification) => item.state === "DONE" || item.state === "FAILED";
const again = (item: Verification) => (finished(item) ? 0 : item.stage === "MODEL" ? 3000 : 1000);

export default function Page() {
  const { id } = useParams<{ id: string }>();
  const path = `/api/verifications/${encodeURIComponent(id)}`;
  const { data: item, error } = useGet<Verification>(path, again);
  // 코드 검증이 끝나면 결과를 먼저 보여 주고, AI 분석이 끝나면 다시 읽는다.
  const ready = item && item.issues !== null;
  const result = useGet<Result>(ready ? `${path}/result?${finished(item) ? "final" : "code"}` : null);
  const shown = result.data ?? result.previous;
  if (error ?? result.error) return <Missing message={(error ?? result.error)!.message} />;
  if (!item) return null;
  if (!shown) return <Progress item={item} />;

  const running = !finished(item);
  const note = running
    ? modelProgress(item)
    : (item.modelFailure ?? (shown.model ? null : CODE_ONLY));
  const info = {
    company: item.company ?? "",
    rceptNo: item.rceptNo,
    tag: `${dateText(item.createdAt)} 검증`,
    verifiedAt: item.createdAt,
    // AI 분석이 끝나면 목록도 바뀐다.
    details: `${path}/details?${running ? "code" : "final"}`,
    note,
    canAnalyze: !running && !shown.model,
    analysisFailed: Boolean(item.modelFailure),
  };
  return <ResultView result={shown} info={info} />;
}

function Progress({ item }: { item: Verification }) {
  const now = stepOf(item);
  return (
    <main className="wrap">
      <div className="narrow" style={{ paddingTop: 44 }}>
        <div className="receipt">
          <div className="slot" />
          <div className="tape progress">
            <h1>{item.company ?? (item.rceptNo ? `접수번호 ${item.rceptNo}` : "공시 검증")}</h1>
            {item.state === "FAILED" ? (
              <div role="alert">
                <p>{item.failure}</p>
                <Link href="/" className="primary">
                  새 검증
                </Link>
              </div>
            ) : (
              <ol aria-live="polite">
                {VERIFY_STEPS.slice(0, item.withModel ? 4 : 3).map((name, index) => (
                  <li key={name} className={index < now ? "done" : index === now ? "now" : undefined}>
                    <span>{name}</span>
                    <span>{index < now ? "완료" : index === now ? (index ? "진행 중" : "대기 중") : ""}</span>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}
