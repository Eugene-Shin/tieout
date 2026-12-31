"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useState } from "react";
import type { Unmatched } from "@/lib/view";
import { useSession } from "./SessionProvider";

/** 첫 화면에서 AI 분석을 알린다. 닫은 것을 기억하지 않아 화면에 새로 들어오면 다시 보인다. */
export function AiGuide() {
  const canAdvise = useCanAdvise();
  const [open, setOpen] = useState(true);
  if (!canAdvise || !open) return null;
  return (
    <Notice className="ai-guide" onClose={() => setOpen(false)}>
      <b className="ai-guide-title">계정과목 이름이 달라도 AI가 찾아 비교합니다!</b>
      <div
        className="ai-guide-example"
        role="img"
        aria-label="예시. 재무상태표의 무형자산 12,480과 감사보고서의 영업권 및 기타의 무형자산 12,048을 AI가 같은 항목으로 연결. 차이 432"
      >
        <p className="ai-guide-unit">
          <span>예시</span>
          <span>백만원</span>
        </p>
        <div className="ai-guide-pair">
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
        <p className="ai-guide-result">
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
      <Go />
    </Notice>
  );
}

/** 결과에서 코드가 짝을 찾지 못한 계정과목을 알린다. onAsk가 있으면 로그인하러 가기 전에 먼저 묻는다. */
export function ResultAiGuide({ unmatched, onStart, onAsk, onClose }: { unmatched: Unmatched; onStart: () => void; onAsk?: () => void; onClose: () => void }) {
  const { place, names, count } = unmatched;
  return (
    <Notice className="ai-guide-line" onClose={onClose}>
      <p>
        <b>
          {place}에서 찾지 못한 계정과목이 {count}개 있습니다!
        </b>
        {names.join(", ")}
        {count > names.length && ` 외 ${count - names.length}개`}. 다른 이름으로 적혀 있을 수 있어 AI가 찾아 비교합니다.
      </p>
      <Go onStart={onStart} onAsk={onAsk} />
    </Notice>
  );
}

/** 로그인하면 AI 분석을 할 수 있는 사람에게만 알린다. */
export function useCanAdvise(): boolean {
  const { session } = useSession();
  return Boolean(session && !session.logins && session.modelReady && session.providers.length);
}

function Notice({ className, onClose, children }: { className: string; onClose: () => void; children: ReactNode }) {
  return (
    <aside className={className} aria-label="AI 분석 안내">
      {children}
      <button type="button" className="ai-guide-close" aria-label="안내 닫기" onClick={onClose}>
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M2 2l12 12M14 2L2 14" />
        </svg>
      </button>
    </aside>
  );
}

function Go({ onStart, onAsk }: { onStart?: () => void; onAsk?: () => void }) {
  const path = usePathname();
  const name = "로그인하고 AI 분석 받기";
  if (onAsk) {
    return (
      <button type="button" className="ai-guide-go" onClick={onAsk}>
        {name}
      </button>
    );
  }
  return (
    <Link href={`/login?next=${encodeURIComponent(path)}`} className="ai-guide-go" onClick={onStart}>
      {name}
    </Link>
  );
}
