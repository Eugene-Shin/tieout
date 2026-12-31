import { describe, expect, it } from "vitest";
import sample from "@/lib/sample.json";
import { byRule, describeItem, itemPlace, latestAmount, matches } from "./details";
import { present } from "./present";
import type { DetailItem, Result } from "./result";
import { resultWorkbook } from "./workbook";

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
    expect(describeItem(found).rows[0]).toMatchObject({ label: "전전기말(2023.12.31)", value: "14,312", place: "XBRL 1,272행" });
    expect(describeItem(found).notes).toEqual(["공시에 없는 항목: 기말현금및현금성자산"]);
    const unknown = item("xbrl-calculation-linkbase", "기타수익");
    expect(latestAmount(unknown)).toBeNull();
    expect(describeItem(unknown).notes).toEqual(["비교할 금액을 읽지 못했습니다."]);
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
