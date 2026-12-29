import type { Metadata } from "next";
import { ResultView } from "@/components/ResultView";
import sample from "@/lib/sample.json";
import type { Result } from "@/lib/result";

export const metadata: Metadata = { title: "으라차차전자 (가상 회사)" };

export default function Page() {
  const info = { company: "으라차차전자", rceptNo: null, tag: "가상 회사", note: null, canAnalyze: false, showAd: true };
  return <ResultView result={sample as Result} info={info} />;
}
