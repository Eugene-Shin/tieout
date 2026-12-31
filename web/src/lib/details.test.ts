import { describe, expect, it } from "vitest";
import sample from "@/lib/sample.json";
import { byRule, describeItem, foldPeriods, itemPlace, latestAmount, matches, tablesOf } from "./details";
import { present } from "./present";
import type { DetailItem, Line, Result } from "./result";
import { resultWorkbook } from "./workbook";
import { adviceOf, relatedText } from "./unverified";

const result = present(sample as Result);
const { details, counts, matrix } = result;
const items = details!.items;
const item = (rule: string, account: string) => items.find((found) => found.rule === rule && found.account === account)!;

describe("일치와 검증 불가 목록", () => {
  it("두 금액과 원문 위치를 보인다", () => {
    const view = describeItem(item("audited-statement-amount", "현금및현금성자산"));
    expect(view.unit).toBe("백만원");
    expect(view.rows.map((row) => [row.label, row.value, row.place])).toEqual([
      ["사업보고서", "18,420", "사업보고서 1,800행"],
      ["감사보고서", "18,420", "연결감사보고서 303행"],
    ]);
    expect(view.notes).toEqual([]);
  });

  it("절을 알면 줄 번호 대신 DART 목차의 이름으로 위치를 적는다", () => {
    const found = item("audited-statement-amount", "현금및현금성자산");
    const [first, second] = found.lines as [Line, Line];
    const view = describeItem({ ...found, lines: [{ ...first, section: "2-1. 연결 재무상태표" }, second] });
    expect(view.rows.map((row) => row.place)).toEqual(["사업보고서 > 2-1. 연결 재무상태표", "연결감사보고서 303행"]);
  });

  it("같은 사유로 검증하지 못한 기간은 한 줄로 묶는다", () => {
    const base = { rule: "equity-component-balance", kind: "pair", verdict: "검증 불가", account: "지배기업 소유주지분 기말 잔액", statement: "자본변동표 ↔ 재무상태표 - 연결", scope: "연결", reason: "재무상태표에 이 항목으로 태깅한 금액이 없음" } as DetailItem;
    const years = ["전기말(2024.12.31)", "당기말(2025.12.31)"].map((periodName, index) => ({ ...base, period: `${2024 + index}-12-31`, periodName, amounts: [{ period: `${2024 + index}-12-31`, periodName, value: "1", file: "a.xbrl", line: 1 }] }));
    const rows = foldPeriods([...years, { ...base, scope: "별도", periodName: "당기말" }]);
    expect(rows.map(itemPlace)).toEqual(["연결 자본변동표 ↔ 재무상태표, 당기말(2025.12.31), 전기말(2024.12.31)", "별도 자본변동표 ↔ 재무상태표, 당기말"]);
    expect(describeItem(rows[0]!).rows.map((row) => row.label)).toEqual(["당기말(2025.12.31)", "전기말(2024.12.31)"]);
    // 이름이 같은 두 계정은 묶지 않는다.
    expect(foldPeriods([...years, ...years])).toHaveLength(4);
  });

  it("합계는 더한 금액과 더한 결과를 모두 보인다", () => {
    const view = describeItem(item("xbrl-calculation-linkbase", "영업이익"));
    expect(view.rows.map((row) => [row.label, row.value])).toEqual([
      ["공시 금액", "15,360"],
      ["매출총이익", "32,975"],
      ["판매비와관리비", "(−) 17,615"],
      ["세부 계정 합계", "15,360"],
    ]);
  });

  it("허용한 단수차이가 있으면 적는다", () => {
    const rounded = { ...item("note-amount", "매출채권"), reported: "1234567", computed: "1235000", difference: "-433", tolerance: "500.5" };
    expect(describeItem(rounded).notes).toEqual(["차이 433원, 단수차이 ±500.5원 허용"]);
  });

  it("비율은 나눈 금액과 구한 비율을 보인다", () => {
    const line = (label: string, value: string) => ({ label, weight: "1", value, file: "정보보호.xlsx", line: 7 });
    const ratio: DetailItem = {
      rule: "kisa-investment-ratio", kind: "ratio", verdict: "일치", account: "비율", statement: "예시", reason: "",
      reported: "4.5", computed: "4.5", difference: "0", tolerance: "0.05", lines: [line("비율", "4.5"), line("투자_정보보호(B)", "45"), line("투자_정보기술(A)", "1000")],
    };
    expect(describeItem(ratio).rows.map((row) => row.value)).toEqual(["4.5%", "45", "1,000", "4.5%"]);
  });

  it("검증하지 못한 항목은 재무제표의 금액과 없는 항목을 보인다", () => {
    const found = items.find((one) => one.missing)!;
    expect(describeItem(found).rows[0]).toMatchObject({ label: "전전기(2023년) 기초", value: "14,312", place: "XBRL 1,272행" });
    expect(describeItem(found).notes).toEqual(["공시에 없는 항목: 기말현금및현금성자산"]);
    const unknown = item("xbrl-calculation-linkbase", "기타수익");
    expect(latestAmount(unknown)).toBeNull();
    expect(describeItem(unknown).rows).toEqual([]);
  });

  it("검증하지 못한 항목에 이 비교에서 읽은 금액과 표를 보인다", () => {
    const base = { verdict: "검증 불가", statement: "예시", reason: "", file: "a.xbrl" } as const;
    const line = (label: string, weight: string, value: string) => ({ label, weight, value, file: "a.xbrl", line: 1200 });
    const equity: DetailItem = { ...base, rule: "equity-component-balance", kind: "pair", account: "이익잉여금", period: "2025-12-31", lines: [line("자본", "1", "-5001")] };
    expect(describeItem(equity).rows[0]).toMatchObject({ label: "2025.12.31", name: "자본변동표", value: "(5,001)", place: "XBRL 1,200행" });
    expect(latestAmount(equity)).toBe("-5001");
    const opening: DetailItem = { ...equity, rule: "opening-equity-balance", periodName: "당반기말(2025.6.30)" };
    expect(describeItem(opening).rows[0]).toMatchObject({ label: "당반기(2025년) 기초", name: "" });
    const parts: DetailItem = { ...base, rule: "xbrl-calculation-linkbase", kind: "sum", account: "영업이익", lines: [line("매출총이익", "1", "7001"), line("판매비", "-1", "2002")] };
    expect(describeItem(parts).heading).toBe("세부 계정");
    expect(describeItem(parts).rows.map((row) => [row.label, row.value])).toEqual([["매출총이익", "7,001"], ["판매비", "(−) 2,002"]]);
    // 합계가 없으므로 세부 금액을 이 계정의 금액처럼 보이지 않는다.
    expect(latestAmount(parts)).toBeNull();
    const place = (label: string, at: number) => ({ label, file: "20260101000001.xml", line: at });
    const tables: DetailItem = { ...base, rule: "note-unit", kind: "pair", account: "주석 표 3개", tables: [place("주석 5 금융상품", 7965), place("주석 5 금융상품", 8133), place("주석 9 유형자산", 8782)] };
    expect(tablesOf(tables)).toEqual([["주석 5 금융상품", "사업보고서 7,965행, 8,133행"], ["주석 9 유형자산", "사업보고서 8,782행"]]);
    const sheets = resultWorkbook(result, { company: "", rceptNo: null, rules: [], details: { ...details!, items: [equity, parts, tables] } });
    expect(sheets.at(-1)!.rows.slice(1).map((row) => row.slice(6, 8))).toEqual([
      [{ number: "-5001" }, "XBRL 1,200행"],
      ["", "매출총이익 7,001원, XBRL 1,200행\n판매비 (−) 2,002원, XBRL 1,200행"],
      ["", "주석 5 금융상품, 사업보고서 7,965행, 8,133행\n주석 9 유형자산, 사업보고서 8,782행"],
    ]);
  });

  it("검증하지 못한 항목에 까닭, 확인할 것, 같은 계정의 다른 비교를 붙인다", () => {
    const note = items.find((one) => one.rule === "note-amount" && one.verdict === "검증 불가")!;
    expect(adviceOf(note)).toMatchObject({ check: "주석에 이 계정의 내역이 있으면 합계를 이 금액과 비교해 주세요." });
    expect(relatedText(note)).toContain("XBRL 금액 대사 일치(당기말, 전기말)");
    expect(relatedText({ ...note, related: [{ rule: "audited-statement-amount", verdict: "오류", periods: ["당기말(2025.12.31)"] }] })).toEqual(["감사보고서 금액 대사 오류(당기말)"]);
    // 적어 두지 않은 사유는 그대로 보인다.
    const tagged = { ...note, account: "지배기업 소유주지분 기말 잔액", reason: "재무상태표에서 같은 금액을 회사 자체 항목(지배기업주주지분)으로 태깅함" };
    expect(adviceOf(tagged).check).toBe('"지배기업주주지분"이 지배기업 소유주지분에 해당하는지 확인해 주세요.');
    expect(adviceOf({ ...note, reason: "모르는 사유" }).why).toBe("모르는 사유.");
    expect(items.filter((one) => one.verdict === "검증 불가").every((one) => !adviceOf(one).why.startsWith(one.reason))).toBe(true);
  });

  it("표의 이름에서 역할 번호와 겹치는 범위를 뺀다", () => {
    expect(itemPlace({ ...items[0]!, statement: "[D210000] 재무상태표, 유동/비유동법 - 연결" })).toBe("연결 재무상태표, 유동/비유동법, 당기말(2025.12.31)");
  });

  it("띄어쓰기와 관계없이 계정과목을 찾고 규칙별로 묶는다", () => {
    expect(matches(items[0]!, "현금 및 현금성")).toBe(true);
    expect(matches(items[0]!, "재고")).toBe(false);
    const groups = byRule(items.filter((one) => one.verdict === "일치"));
    expect(groups[0]).toEqual(["XBRL 금액 대사", expect.objectContaining({ length: 96 })]);
  });

  it("예시의 목록이 요약의 수와 대조표에 맞는다", () => {
    expect(items.filter((one) => one.verdict === "일치")).toHaveLength(counts.consistent);
    expect(items.filter((one) => one.verdict === "검증 불가")).toHaveLength(counts.unverifiable);
    expect(details!.cells).toHaveLength(matrix!.rows.length);
  });

  it("엑셀에 모두 한 줄씩 적는다", () => {
    const sheets = resultWorkbook(result, { company: "", rceptNo: null, rules: [], details });
    expect(sheets.map((sheet) => sheet.name)).toEqual(["요약", "지적사항", "일치", "검증 불가"]);
    expect(sheets[2]!.rows).toHaveLength(counts.consistent + 1);
    expect(sheets[3]!.rows).toHaveLength(counts.unverifiable + 1);
    expect(sheets[2]!.rows[1]!.slice(0, 8)).toEqual([
      "XBRL 금액 대사", "현금및현금성자산", "연결", "XBRL과 재무상태표", "당기말(2025.12.31)", "XBRL", { number: "18420000000" }, "XBRL 302행",
    ]);
    expect(sheets[3]!.rows[1]!.slice(2, 8)).toEqual([
      "현금및현금성자산", "연결", "재무제표 본문과 주석", "당기말(2025.12.31)", { number: "18420000000" }, "XBRL 302행",
    ]);
    // 열의 수와 너비의 수가 다르면 필터가 어긋난다.
    for (const sheet of sheets) expect(new Set(sheet.rows.map((row) => row.length))).toEqual(new Set([sheet.widths.length]));
  });
});
