"use client";

import { useState } from "react";
import { Chevron } from "@/components/icons";
import { Tabs } from "@/components/Tabs";
import { useRules } from "@/components/useRules";
import { ruleRows } from "@/lib/rules";
import { VERDICT_CLASS } from "@/lib/view";

const TIERS = {
  전체: "",
  A: "XBRL 표준이 계산 방법을 정한 규칙",
  B: "회계기준이나 공시서식 작성기준이 정한 규칙",
  C: "근거 조항은 있지만 두 금액이 꼭 같아야 한다고 정하지는 않은 규칙",
  D: "근거 조항이 없어 참고로만 보여 주는 규칙",
};
type Tier = keyof typeof TIERS;

export default function Page() {
  const { data, error } = useRules();
  const [tier, setTier] = useState<Tier>("전체");
  const rows = ruleRows(data ?? []);
  return (
    <main className="wrap page">
      <h1 className="page-title" style={{ marginBottom: 14 }}>
        검증 규칙 {data && <span className="num">{rows.length}</span>}
      </h1>
      <Tabs
        tabs={(Object.keys(TIERS) as Tier[]).map((key) => ({ key, name: key === "전체" ? key : `${key}등급` }))}
        selected={tier}
        onSelect={setTier}
      />
      <p className="tier-note">{TIERS[tier]}</p>
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {data && (
        <div className="tape sheet">
          {rows
            .filter((row) => tier === "전체" || row.tier === tier)
            .map((row) => (
              <details key={row.id} className="rule">
                <summary>
                  <b className="num tier">{row.tier}</b>
                  <b>{row.name}</b>
                  <span className="source">{row.document}</span>
                  <span className="highest">
                    <small>최고 판정</small>
                    <span className={VERDICT_CLASS[row.highest]}>{row.highest}</span>
                  </span>
                  <Chevron dim />
                </summary>
                <dl>
                  <dt>비교</dt>
                  <dd>{row.pair}</dd>
                  <dt>근거</dt>
                  <dd>
                    <a href={row.url} target="_blank" rel="noreferrer">
                      {row.document}
                    </a>{" "}
                    {row.clause}
                  </dd>
                  <dt>적용 기간</dt>
                  <dd>{row.years}</dd>
                  <dt>적용 보고서</dt>
                  <dd>{row.reports}</dd>
                  <dt>유의 사항</dt>
                  <dd>{row.caution}</dd>
                </dl>
              </details>
            ))}
        </div>
      )}
      <p className="fine">위 규칙에 없는 항목은 검증하지 않습니다. 지적사항이 없어도 오류가 남아 있을 수 있습니다.</p>
    </main>
  );
}
