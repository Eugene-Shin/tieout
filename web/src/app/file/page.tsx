"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ResultView } from "@/components/ResultView";
import type { Result } from "@/lib/result";
import { uploadedResult } from "@/lib/uploaded";

const NOTE = "파일은 삭제했습니다. 이 화면을 나가면 결과도 사라지니 필요하면 내려받으세요.";

export default function Page() {
  const router = useRouter();
  const [result] = useState<Result | null>(uploadedResult);
  useEffect(() => {
    // 새로 고치면 결과가 남아 있지 않다.
    if (!result) router.replace("/");
  }, [result, router]);
  if (!result) return null;
  const info = { company: "", rceptNo: null, tag: "공시 전 파일", note: NOTE, canAnalyze: false, showAd: false };
  return <ResultView result={result} info={info} />;
}
