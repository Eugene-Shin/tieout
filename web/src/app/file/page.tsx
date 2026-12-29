"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ConsentDialog } from "@/components/ConsentDialog";
import { ResultView } from "@/components/ResultView";
import { useSession } from "@/components/SessionProvider";
import { keepUploaded, uploadedNow } from "@/lib/uploaded";
import { useFileAnalysis } from "@/lib/useFileAnalysis";

const NONE: File[] = [];
const NOTE = "파일은 삭제했습니다. 이 화면을 나가면 결과도 사라지니 필요하면 내려받으세요.";

export default function Page() {
  const router = useRouter();
  const { session } = useSession();
  const [uploaded] = useState(uploadedNow);
  const [result, setResult] = useState(uploaded?.result);
  const [asking, setAsking] = useState(false);
  const isOpen = Boolean(session?.logins && session.draftAnalysis);
  const analysis = useFileAnalysis(uploaded?.files ?? NONE, isOpen, setResult);
  const { state, kept } = analysis;
  useEffect(() => {
    // 새로 고치면 결과가 남아 있지 않다.
    if (!result) router.replace("/");
  }, [result, router]);
  // 화면을 나간 뒤 뒤로 가기로 돌아와도 보이지 않게 지운다. 분석하고 있으면 이어 볼 수 있게 둔다.
  const isKept = useRef(false);
  useEffect(() => {
    isKept.current = state !== "idle" && Boolean(kept?.isMine);
  }, [state, kept]);
  useEffect(
    () => () => {
      if (!isKept.current) keepUploaded(null);
    },
    [],
  );
  if (!result) return null;
  // 정보보호 공시에는 AI가 확인할 것이 없다.
  const canAnalyze = session?.draftAnalysis && !result.model && result.report !== "정보보호 공시" && state !== "running";
  const info = {
    company: "",
    rceptNo: null,
    tag: "공시 전 파일",
    note: analysis.note ?? NOTE,
    canAnalyze: false,
    // 멈춘 분석을 잇는 것은 이미 동의했다.
    onAnalyze: canAnalyze ? () => (kept?.isMine ? void analysis.start() : setAsking(true)) : undefined,
    onStop: state !== "idle" && kept?.isMine ? () => void analysis.stop() : undefined,
    analysisFailed: state === "failed",
    showAd: false,
  };
  return (
    <>
      <ResultView result={result} info={info} />
      {asking && <ConsentDialog replaces={Boolean(kept && !kept.isMine)} isExternal={Boolean(session?.modelProvider)} onAgree={() => void analysis.start()} onClose={() => setAsking(false)} />}
    </>
  );
}
