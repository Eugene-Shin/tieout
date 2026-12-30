import type { Metadata } from "next";
import { ResultView } from "@/components/ResultView";
import sample from "@/lib/sample.json";
import type { Result } from "@/lib/result";

export const metadata: Metadata = {
  title: "검증 결과 예시, 으라차차전자 (가상 회사)",
  description: "가상 회사의 사업보고서로 만든 검증 결과 예시입니다. 지적사항, 대조표, 검증 불가 항목을 볼 수 있습니다.",
  alternates: { canonical: "/example" },
};

export default function Page() {
  const info = { company: "으라차차전자", rceptNo: null, tag: "가상 회사", note: null, canAnalyze: false, isExample: true };
  return <ResultView result={sample as Result} info={info} />;
}
