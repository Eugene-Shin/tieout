"use client";

import { useState } from "react";
import { countText, dayText, spanText } from "@/lib/admin";
import { NameList } from "./NameList";
import { Period } from "./Period";
import { useAdmin } from "./useAdmin";

interface Uses {
  days: { day: string; counts: Record<string, number> }[];
  funnel: { visitors: number; verified: number; signedIn: number; analyzed: number };
  modelSeconds: number | null;
}

/** 이용자가 쓴 기능. 서버의 Uses.Use에 있는 이름이다. */
const FEATURES: Record<string, string> = {
  VERIFY: "공시 조회 검증",
  BATCH: "여러 건 등록(공시 수)",
  FILE: "공시 전 파일 검증",
  AI: "AI 분석 요청",
  FILE_AI: "공시 전 파일 AI 분석",
  EXCEL: "엑셀 내려받기",
  MATRIX: "대조표 열기",
  CONSISTENT: "일치 목록 열기",
  UNVERIFIABLE: "검증 불가 열기",
  SUGGESTION: "회사 이름 추천 고르기",
};
/** 그 결과로 일어난 일. */
const RESULTS: Record<string, string> = {
  SIGN_UP: "가입",
  VERIFY_DONE: "검증 완료",
  VERIFY_FAILED: "검증 실패",
  AI_DONE: "AI 분석 완료",
  AI_FAILED: "AI 분석 실패",
  LIMIT: "하루 한도로 거절",
};
const ALL = Object.entries({ ...RESULTS, ...FEATURES });

export function UseStats() {
  const [days, setDays] = useState(7);
  const { data, previous, error } = useAdmin<Uses>(`/api/admin/uses?days=${days}`);
  const uses = data ?? previous;
  const total = (name: string) => uses?.days.reduce((sum, { counts }) => sum + (counts[name] ?? 0), 0) ?? 0;
  return (
    <>
      <Period days={days} onChange={setDays} />
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {uses && (
        <>
          <dl className="figures">
            {Object.entries(RESULTS).map(([name, label]) => (
              <div key={name}>
                <dt>{label}</dt>
                <dd className="num">{countText(total(name))}</dd>
              </div>
            ))}
            {uses.modelSeconds !== null && (
              <div>
                <dt>AI 분석 시간(가운데값)</dt>
                <dd>{spanText(uses.modelSeconds)}</dd>
              </div>
            )}
          </dl>
          <div className="name-lists">
            <Funnel {...uses.funnel} />
            <NameList
              title="쓴 기능"
              unit="횟수"
              items={Object.entries(FEATURES)
                .map(([name, label]) => ({ name: label, count: total(name) }))
                .sort((a, b) => b.count - a.count)}
            />
          </div>
          <details className="admin-details">
            <summary>날짜별 표</summary>
            <div className="scroll">
              <table className="admin-table wide">
                <thead>
                  <tr>
                    <th>날짜</th>
                    {ALL.map(([name, label]) => (
                      <th key={name} className="right">
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {uses.days.toReversed().map(({ day, counts }) => (
                    <tr key={day} className="num">
                      <td>{dayText(day)}</td>
                      {ALL.map(([name]) => (
                        <td key={name} className="right">
                          {countText(counts[name] ?? 0)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          <p className="fine">AI 분석은 맡긴 날과 끝난 날이 다를 수 있습니다. 저장된 결과를 다시 연 것은 AI 분석 완료에 세지 않습니다.</p>
        </>
      )}
    </>
  );
}

function Funnel({ visitors, verified, signedIn, analyzed }: Uses["funnel"]) {
  const steps = [
    { name: "방문", count: visitors },
    { name: "검증을 맡김", count: verified },
    { name: "로그인함", count: signedIn },
    { name: "AI 분석을 맡김", count: analyzed },
  ];
  return (
    <section>
      <h2 className="setting-title">
        방문에서 이어진 일 <small className="muted">방문자</small>
      </h2>
      <ul className="name-list">
        {steps.map(({ name, count }) => {
          const percent = visitors ? Math.round((count / visitors) * 100) : 0;
          return (
            <li key={name}>
              <span>{name}</span>
              <b>
                {countText(count)}명, {percent}%
              </b>
              <i style={{ width: `${percent}%` }} />
            </li>
          );
        })}
      </ul>
    </section>
  );
}
