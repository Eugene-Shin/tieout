import { mkdtempSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import sample from "@/lib/sample.json";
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
    expect(sheets[2]!.rows[1]!.slice(0, 3)).toEqual(["매출채권", "매출채권 및 기타채권", "연결 재무상태표"]);
  });
});
