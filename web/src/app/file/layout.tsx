import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = { title: "공시 전 파일 검증 결과", robots: { index: false } };

export default function Layout({ children }: { children: ReactNode }) {
  return children;
}
