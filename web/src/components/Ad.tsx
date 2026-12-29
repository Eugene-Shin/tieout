"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { useSession } from "./SessionProvider";

/** 로그인하지 않은 사람에게 AI 분석을 알린다. */
export function Ad({ onStart }: { onStart?: () => void }) {
  const { session } = useSession();
  const path = usePathname();
  const [open, setOpen] = useState(true);
  if (!session || session.logins || !session.modelReady || session.providers.length === 0) return null;
  if (!open) {
    return (
      <div className="wrap">
        <button type="button" className="ad-open" onClick={() => setOpen(true)}>
          AI 분석 안내 보기
          <svg width="14" height="9" viewBox="0 0 16 9" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M1 1l7 7 7-7" />
          </svg>
        </button>
      </div>
    );
  }
  return (
    <div className="wrap">
      <aside className="ad" aria-label="AI 분석 안내">
        <b className="ad-title">계정과목 이름이 달라도 AI가 찾아 비교합니다!</b>
        <div
          className="ad-example"
          role="img"
          aria-label="예시. 재무상태표의 무형자산 12,480과 감사보고서의 영업권 및 기타의 무형자산 12,048을 AI가 같은 항목으로 연결. 차이 432"
        >
          <p className="ad-unit">
            <span>예시</span>
            <span>백만원</span>
          </p>
          <div className="ad-pair">
            <p>
              <span>재무상태표</span>
              <b>무형자산</b>
              <span className="num">12,480</span>
            </p>
            <p>
              <span>감사보고서</span>
              <b>영업권 및 기타의 무형자산</b>
              <span className="num">12,048</span>
            </p>
          </div>
          <p className="ad-result">
            <span>AI가 같은 항목으로 연결</span>
            <svg width="100%" height="12" aria-hidden="true">
              <line x1="0" y1="6" x2="100%" y2="6" stroke="currentColor" strokeWidth="1.5" />
            </svg>
            <svg width="8" height="12" viewBox="0 0 8 12" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
              <path d="M1 1l6 5-6 5" />
            </svg>
            <b>
              차이 <span className="num">432</span>
            </b>
          </p>
        </div>
        <Link href={`/login?next=${encodeURIComponent(path)}`} className="ad-go" onClick={onStart}>
          로그인하고 AI 분석 받기
        </Link>
        <button type="button" className="ad-close" aria-label="광고 닫기" onClick={() => setOpen(false)}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M2 2l12 12M14 2L2 14" />
          </svg>
        </button>
      </aside>
    </div>
  );
}
