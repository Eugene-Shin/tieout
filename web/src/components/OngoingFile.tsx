"use client";

import Link from "next/link";
import { useState } from "react";
import { type Analysis, messageOf } from "@/lib/api";
import { uploadedNow } from "@/lib/uploaded";
import { ANALYSES, forget } from "@/lib/useFileAnalysis";
import { useGet } from "@/lib/useGet";
import { useSession } from "./SessionProvider";

const again = ({ analysis }: { analysis: Analysis | null }) => (analysis ? 10_000 : 0);

/** 화면을 닫은 사이에도 서버가 분석하고 있는 공시 전 파일. */
export function OngoingFile() {
  const { session } = useSession();
  const isOpen = Boolean(session?.logins && session.draftAnalysis);
  const { data, reload } = useGet<{ analysis: Analysis | null }>(isOpen ? ANALYSES : null, again);
  const [problem, setProblem] = useState("");
  const analysis = data?.analysis;
  if (!analysis) return null;
  const { state, questions, asked } = analysis;
  const now =
    state === "ANSWERED"
      ? "공시 전 파일의 AI 분석이 끝났습니다."
      : state === "FAILED"
        ? "공시 전 파일의 AI 분석이 멈췄습니다."
        : `공시 전 파일을 AI로 분석하고 있습니다. 질문 ${questions}개 중 ${asked}개 완료.`;
  const isEnded = state === "ANSWERED" || state === "FAILED";
  return (
    <div className="ongoing">
      <p>
        <b>{now}</b> {!uploadedNow() && "올린 파일은 서버에 보관하지 않습니다. 이어서 보려면 같은 파일을 다시 올려 주세요. "}
      </p>
      <p>
        {session?.modelProvider && `이미 동의한 분석이라 필요한 질문을 ${session.modelProvider}에 더 보낼 수 있습니다. `}
        {isEnded ? `질문과 답은 약 ${Math.max(1, Math.round(analysis.keptSeconds / 60))}분 뒤 삭제됩니다.` : "질문과 답은 분석이 끝나고 1시간 뒤 삭제됩니다."}
      </p>
      <div>
        {uploadedNow() && (
          <Link href="/file" className="button">
            이어 보기
          </Link>
        )}
        <button
          type="button"
          className="button"
          onClick={() =>
            forget(analysis.id)
              .then(reload)
              .catch((error) => setProblem(messageOf(error)))
          }
        >
          {state === "ANSWERED" ? "지금 삭제" : "분석 그만두기"}
        </button>
      </div>
      {problem && (
        <p role="alert" className="problem">
          {problem}
        </p>
      )}
    </div>
  );
}
