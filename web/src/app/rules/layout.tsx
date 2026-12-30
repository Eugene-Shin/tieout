import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "검증 규칙",
  description: "공시 금액을 비교하는 규칙과 규칙마다 근거로 삼은 공식 문서, 적용하는 보고서, 낼 수 있는 판정을 볼 수 있습니다.",
  alternates: { canonical: "/rules" },
};

export default function Layout({ children }: { children: ReactNode }) {
  return children;
}
