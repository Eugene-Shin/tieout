import { mkdtempSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import sample from "@/lib/sample.json";
import { present } from "./present";
import type { Result } from "./result";
import { resultWorkbook } from "./workbook";
import { xlsx } from "./xlsx";

/** 압축을 표준 도구로 풀어 CRC와 목차가 맞는지도 함께 본다. */
function read(file: Uint8Array, name: string): string {
  const path = join(mkdtempSync(join(tmpdir(), "xlsx-")), "book.xlsx");
  writeFileSync(path, file);
  execFileSync("unzip", ["-tq", path]);
  return execFileSync("unzip", ["-p", path, name], { encoding: "utf8" });
}

describe("엑셀", () => {
  it("글자는 글자로, 금액은 자릿수를 잃지 않은 숫자로 적는다", () => {
    const file = xlsx([{ name: "표", widths: [10], rows: [["이름"], ['=1+1 & <b>"'], [{ number: "12345678901234567" }]] }]);
    const sheet = read(file, "xl/worksheets/sheet1.xml");
    expect(sheet).toContain('t="inlineStr" s="0"><is><t xml:space="preserve">=1+1 &amp; &lt;b&gt;"</t>');
    expect(sheet).toContain("<v>12345678901234567</v>");
  });

  it("음수는 값을 그대로 두고 표시 형식만 괄호로 한다", () => {
    const file = xlsx([{ name: "표", widths: [10], rows: [["금액"], [{ number: "-456618627" }], [{ number: "-8.55" }]] }]);
    expect(read(file, "xl/worksheets/sheet1.xml")).toContain('<c r="A2" s="2"><v>-456618627</v></c>');
    expect(read(file, "xl/worksheets/sheet1.xml")).toContain('<c r="A3" s="4"><v>-8.55</v></c>');
    expect(read(file, "xl/styles.xml")).toContain('formatCode="#,##0_);\\(#,##0\\)"');
  });

  it("목록은 첫 줄을 고정하고 거를 수 있게 한다", () => {
    const rows = [["이름", "원문"], ["가", { link: "https://dart.fss.or.kr/?a=1&b=2", text: "보기" }]];
    const file = xlsx([{ name: "표", isList: true, widths: [10, 10], rows }, { name: "글", widths: [10], rows: [["이름"]] }]);
    const sheet = read(file, "xl/worksheets/sheet1.xml");
    expect(sheet).toContain('<pane ySplit="1"');
    expect(sheet).toContain('<autoFilter ref="A1:B2"/>');
    expect(sheet).toContain('<f>HYPERLINK("https://dart.fss.or.kr/?a=1&amp;b=2","보기")</f><v>보기</v>');
    expect(read(file, "xl/styles.xml").match(/wrapText="1"/g)).toHaveLength(5);
    expect(read(file, "xl/worksheets/sheet2.xml")).not.toContain("autoFilter");
  });

  it("지적사항에 원문의 위치와 주소를, 요약에 검증일과 규칙 버전을 적는다", () => {
    const sheets = resultWorkbook(present(sample as Result), { company: "", rceptNo: "20260310000001", verifiedAt: "2026-12-31T03:00:00Z", rules: [] });
    const [head, first] = sheets[1]!.rows;
    const cell = (name: string) => first![head!.indexOf(name)];
    expect([cell("연결·별도"), cell("재무제표"), cell("기간")]).toEqual(["연결", "자본변동표 ↔ 재무상태표", "당기말(2025.12.31)"]);
    expect([cell("원문 위치 1"), cell("원문 위치 2")]).toEqual(["XBRL 1,311행", "XBRL 412행"]);
    expect(cell("DART 원문")).toMatchObject({ link: "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310000001" });
    const about = new Map(sheets[0]!.rows.map(([name, value]) => [name, value]));
    expect(about.get("검증일")).toBe("2026. 12. 31.");
    expect(about.get("금액 단위")).toBe("원 (비율은 %)");
    expect(about.get("규칙 버전")).toContain("주석 금액 대사 v");
  });

  it("XML에 쓸 수 없는 글자는 뺀다", () => {
    const sheet = read(xlsx([{ name: "표", widths: [10], rows: [["a\u0000\u000bb"]] }]), "xl/worksheets/sheet1.xml");
    expect(sheet).toContain(">ab</t>");
  });

  it("AI가 낸 원인에는 추정이라고 적는다", () => {
    const sheets = resultWorkbook(sample as Result, { company: "으라차차전자 (가상 회사)", rceptNo: null, rules: [] });
    expect(sheets.map((s) => s.name)).toEqual(["요약", "지적사항", "검증 불가"]);
    const [head, , second] = sheets[1]!.rows;
    expect(second![head!.indexOf("원인")]).toBe("전기 금액 기재 (AI 추정)");
    expect(sheets[1]!.rows[4]![head!.indexOf("원인")]).toBe("부호 반대");
    expect(second![head!.indexOf("차이")]).toEqual({ number: "500000000" });
  });

  it("AI가 이어서 일치한 계정은 따로 적는다", () => {
    const matched = [{ rule: "audited-statement-amount", account: "매출채권", statement: "재무상태표", scope: "연결", target: "매출채권 및 기타채권" }];
    const sheets = resultWorkbook({ ...(sample as Result), matched }, { company: "", rceptNo: null, rules: [] });
    expect(sheets.map((s) => s.name)).toEqual(["요약", "지적사항", "AI 매칭", "검증 불가"]);
    expect(sheets[2]!.rows[1]!.slice(0, 3)).toEqual(["매출채권", "매출채권 및 기타채권", "연결"]);
  });
});
