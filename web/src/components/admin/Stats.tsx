"use client";

import { useState } from "react";
import { countryName, countText, dayText } from "@/lib/admin";
import { DayChart } from "./DayChart";
import { type Named, NameList } from "./NameList";
import { Period } from "./Period";
import { useAdmin } from "./useAdmin";

interface Visits {
  visitors: number;
  views: number;
  days: { day: string; visitors: number; views: number }[];
  screens: Named[];
  landings: Named[];
  referrers: Named[];
  promotions: Named[];
  devices: Named[];
  countries: Named[];
}

/** 서버의 Visits.SCREENS에 있는 화면. */
const SCREENS: Record<string, string> = {
  "/": "새 검증",
  "/example": "가상 회사 예시",
  "/list": "검증 목록",
  "/results": "검증 결과",
  "/filings": "공시별 결과",
  "/file": "공시 전 파일 결과",
  "/rules": "규칙",
  "/notices": "공지사항",
  "/login": "로그인",
  "/account": "계정",
  "/connect": "앱 연결",
  "/terms": "이용약관",
  "/privacy": "개인정보 처리방침",
};

export function Stats() {
  const [days, setDays] = useState(7);
  const { data, previous, error } = useAdmin<Visits>(`/api/admin/visits?days=${days}`);
  const visits = data ?? previous;
  const screenName = (name: string) => SCREENS[name] ?? name;
  return (
    <>
      <Period days={days} onChange={setDays} />
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {visits && (
        <>
          <dl className="figures">
            <div>
              <dt>방문자</dt>
              <dd className="num">{countText(visits.visitors)}</dd>
            </div>
            <div>
              <dt>화면 조회</dt>
              <dd className="num">{countText(visits.views)}</dd>
            </div>
          </dl>
          {visits.days.length > 1 && (
            <div className="charts">
              <DayChart name="하루 방문자" days={visits.days.map(({ day, visitors }) => ({ day, value: visitors }))} />
              <DayChart name="하루 화면 조회" days={visits.days.map(({ day, views }) => ({ day, value: views }))} />
            </div>
          )}
          <details className="admin-details">
            <summary>표로 보기</summary>
            <table className="admin-table">
              <thead>
                <tr>
                  <th>날짜</th>
                  <th className="right">방문자</th>
                  <th className="right">화면 조회</th>
                </tr>
              </thead>
              <tbody>
                {visits.days.toReversed().map((day) => (
                  <tr key={day.day} className="num">
                    <td>{dayText(day.day)}</td>
                    <td className="right">{countText(day.visitors)}</td>
                    <td className="right">{countText(day.views)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
          <div className="name-lists">
            <NameList title="들어온 사이트" unit="방문자" items={visits.referrers} />
            <NameList title="홍보 링크" unit="방문자" items={visits.promotions} />
            <NameList title="처음 본 화면" unit="방문자" items={visits.landings} nameOf={screenName} />
            <NameList title="화면별 조회" unit="조회" items={visits.screens} nameOf={screenName} />
            <NameList title="기기" unit="방문자" items={visits.devices} />
            <NameList title="나라" unit="방문자" items={visits.countries} nameOf={countryName} />
          </div>
          <p className="fine">
            IP 주소와 브라우저가 같으면 한 방문자로 셉니다. 검색 로봇과 운영자의 방문은 세지 않습니다. 나라는 IPv4 주소만 알 수 있습니다.
          </p>
        </>
      )}
    </>
  );
}
