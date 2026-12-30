import { describe, expect, it } from "vitest";
import { type CatalogRule, family, ruleRows, ruleText } from "./rules";

const rule = (id: string, over: Partial<CatalogRule> = {}): CatalogRule => ({
  id,
  tier: "C",
  highest: "불일치 가능성",
  source: { document: "가이드라인", clause: "10쪽", url: "https://example.com" },
  validFrom: "2023-01-01",
  validTo: null,
  reports: ["정보보호 공시"],
  ...over,
});

describe("규칙 목록", () => {
  it("기준이 바뀐 해마다 나눈 규칙은 한 줄로 보이고, 지금 등급으로 적용한 기간을 적는다", () => {
    const rows = ruleRows([
      rule("kisa-staff-ratio-before-2019", { tier: "D", validFrom: "2016-01-01", validTo: "2018-12-31" }),
      rule("kisa-staff-ratio"),
      rule("kisa-staff-ratio-2019", { validFrom: "2019-01-01", validTo: "2022-12-31" }),
    ]);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ name: "정보보호 인력 비율", tier: "C", years: "2019년 ~ 현재" });
  });

  it("제1118호의 규칙은 등급과 기간이 달라 따로 보인다", () => {
    const rows = ruleRows([
      rule("equity-component-balance", { tier: "B", validFrom: "2011-01-01", validTo: "2026-12-31" }),
      rule("equity-component-balance-1118", { validFrom: "2027-01-01" }),
    ]);
    expect(rows.map((r) => [r.name, r.tier, r.years])).toEqual([
      ["자본 항목 기말잔액", "B", "2011년 ~ 2026년"],
      ["자본 항목 기말잔액 (제1118호)", "C", "2027년부터"],
    ]);
    expect(rows[1]!.caution).not.toContain('"오류"로 판정');
  });

  it("한 해만 쓰는 규칙은 그 해만 적는다", () => {
    const [row] = ruleRows([rule("line-item-reconciliation", { validFrom: "2027-01-01", validTo: "2027-12-31" })]);
    expect(row).toMatchObject({ name: "손익 항목별 조정표", years: "2027년" });
  });

  it("등급 순서로 놓는다", () => {
    const rows = ruleRows([rule("note-unit"), rule("closing-cash-balance", { tier: "B" })]);
    expect(rows.map((r) => r.tier)).toEqual(["B", "C"]);
  });

  it("모르는 규칙도 이름 대신 id로 보인다", () => {
    expect(family("new-rule")).toBe("new-rule");
    expect(ruleText("new-rule").name).toBe("new-rule");
  });
});
