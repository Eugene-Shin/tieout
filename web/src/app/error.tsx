"use client";

import { Missing } from "@/components/Missing";

/** 뜻밖의 오류. 두지 않으면 Next.js의 영어 화면이 나온다. */
export default function ErrorPage() {
  return <Missing message="화면을 표시하지 못했습니다. 새로 고쳐 주세요." />;
}
