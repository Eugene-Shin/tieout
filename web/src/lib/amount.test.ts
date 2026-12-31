import { describe, expect, it } from "vitest";
import { commonUnit, formatAmount, MILLION, PERCENT, roundAmount } from "./amount";

describe("금액 표시", () => {
  it("모든 금액이 나누어떨어지는 가장 큰 단위를 고른다", () => {
    expect(commonUnit(["79835000000", "-900000000", "0", null]).name).toBe("백만원");
    expect(commonUnit(["1234000", "5000"]).name).toBe("천원");
    expect(commonUnit(["-281", "281"]).name).toBe("원");
    expect(commonUnit(["0"]).name).toBe("원");
  });

  it("단위에 맞춰 적고 음수는 공시처럼 괄호로 묶으며 자릿수를 잃지 않는다", () => {
    expect(formatAmount("-900000000", MILLION)).toBe("(900)");
    expect(formatAmount("2500000", MILLION)).toBe("2.5");
    expect(formatAmount("0", MILLION)).toBe("0");
    expect(formatAmount("-12345678901234567890")).toBe("(12,345,678,901,234,567,890)");
    expect(formatAmount("8.55", PERCENT)).toBe("8.55");
  });

  it("한눈에 보는 표에서는 단위보다 작은 자리를 반올림한다", () => {
    expect(roundAmount("142152406912")).toBe("142,152");
    expect(roundAmount("1500000")).toBe("2");
    expect(roundAmount("-10257566258")).toBe("(10,258)");
    expect(roundAmount("300000")).toBe("300,000원");
    expect(roundAmount("-281")).toBe("(281)원");
  });
});
