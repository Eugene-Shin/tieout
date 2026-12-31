"use client";

import { useParams } from "next/navigation";
import { ResultView } from "@/components/ResultView";
import { Missing } from "@/components/Missing";
import type { Filing } from "@/lib/api";
import type { Result } from "@/lib/result";
import { useGet } from "@/lib/useGet";
import { CODE_ONLY, dateText } from "@/lib/view";

export default function Page() {
  const { rceptNo } = useParams<{ rceptNo: string }>();
  const path = `/api/filings/${encodeURIComponent(rceptNo)}`;
  const filing = useGet<Filing>(path);
  const result = useGet<Result>(`${path}/result`);
  const error = filing.error ?? result.error;
  if (error) return <Missing message={error.message} />;
  if (!filing.data || !result.data) return null;
  const info = {
    company: filing.data.company,
    rceptNo,
    tag: `${dateText(filing.data.createdAt)} 검증`,
    verifiedAt: filing.data.createdAt,
    details: `${path}/details`,
    note: result.data.model ? null : CODE_ONLY,
    canAnalyze: !result.data.model,
  };
  return <ResultView result={result.data} info={info} />;
}
