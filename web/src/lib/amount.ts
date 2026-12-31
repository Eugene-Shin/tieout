/**
 * 금액을 보기 좋게 적는다. 계산은 하지 않는다. 금액의 비교와 합산은 검증 코드(worker/verifier)만 한다.
 * 큰 금액의 자릿수를 잃지 않게 숫자로 바꾸지 않고 글자로 다룬다.
 */

export interface Unit {
  name: "원" | "천원" | "백만원" | "%";
  zeros: number;
}

const WON: Unit = { name: "원", zeros: 0 };
export const MILLION: Unit = { name: "백만원", zeros: 6 };
const UNITS: Unit[] = [MILLION, { name: "천원", zeros: 3 }, WON];
export const PERCENT: Unit = { name: "%", zeros: 0 };

/** 모든 금액이 나누어떨어지는 가장 큰 단위. 공시에 적힌 단위와 대개 같다. */
export function commonUnit(values: (string | null)[]): Unit {
  const amounts = values.filter((value) => value !== null && value !== "0");
  if (amounts.length === 0) return WON;
  return UNITS.find(({ zeros }) => amounts.every((v) => v?.endsWith("0".repeat(zeros)) && (zeros === 0 || !v.includes(".")))) ?? WON;
}

/** 음수는 공시 원문처럼 괄호로 묶는다. */
export function formatAmount(value: string, unit: Unit = WON): string {
  const negative = value.startsWith("-");
  const [whole = "", fraction = ""] = value.replace("-", "").split(".");
  const digits = whole.padStart(unit.zeros + 1, "0");
  const cut = digits.length - unit.zeros;
  const rest = (digits.slice(cut) + fraction).replace(/0+$/, "");
  const grouped = digits.slice(0, cut).replace(/\B(?=(\d{3})+$)/g, ",");
  const amount = grouped + (rest && `.${rest}`);
  return negative ? `(${amount})` : amount;
}

/** 한눈에 보는 표에서만 쓴다. 백만원보다 작은 자리는 반올림하고, 백만원이 안 되는 금액은 원으로 적는다. */
export function roundAmount(value: string): string {
  const [whole = "0"] = value.split(".");
  if (whole !== "0" && withoutSign(whole).length <= MILLION.zeros) return `${formatAmount(whole)}원`;
  const size = 10n ** BigInt(MILLION.zeros);
  const won = BigInt(whole);
  const rounded = (won < 0n ? won - size / 2n : won + size / 2n) / size;
  return formatAmount(String(rounded));
}

export function withoutSign(value: string): string {
  return value.replace("-", "");
}
