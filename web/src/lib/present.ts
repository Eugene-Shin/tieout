import type { DetailItem, Details, Issue, Result } from "./result";
import { documentName, type Fiscal, periodText, withoutCode } from "./view";

/** 결과 JSON의 내부 이름과 말을 회계 실무에서 쓰는 말로 바꾼다. 판정과 금액은 그대로 둔다. */

/** 규칙이 가리키는 XBRL 항목. 공시에 그 항목이 없으면 회사가 붙인 이름도 없어 여기의 것을 쓴다. */
const CONCEPT_NAME: Record<string, string> = {
  "ifrs-full_CashAndCashEquivalents": "현금및현금성자산",
  "ifrs-full_CashFlowsFromUsedInOperatingActivities": "영업활동현금흐름",
  "ifrs-full_Equity": "자본총계",
  "ifrs-full_EquityAttributableToOwnersOfParent": "지배기업 소유주지분",
  "ifrs-full_IssuedCapital": "자본금",
  "ifrs-full_NoncontrollingInterests": "비지배지분",
  "ifrs-full_RetainedEarnings": "이익잉여금",
  dart_CashAndCashEquivalentsAtBeginningOfPeriodCf: "기초현금및현금성자산",
  dart_CashAndCashEquivalentsAtEndOfPeriodCf: "기말현금및현금성자산",
  dart_EquityAtBeginningOfPeriod: "기초자본",
};
const CONCEPT = /(?:ifrs-full|ifrs|dart|dart-gcd|entity\d+)_\w+/g;

function named(text: string): string {
  return text.replace(CONCEPT, (concept) => CONCEPT_NAME[concept.replace(/Member$/, "")] ?? "한글 이름이 없는 항목");
}

/** 받침이 있는 "본문"에 붙던 조사를 받침이 없는 "보고서"에 맞춘다. */
const OPEN: Record<string, string> = { 은: "는", 이: "가", 을: "를", 과: "와" };

export function plainText(text: string, fiscal: Fiscal): string {
  const report = reportKind(fiscal.report);
  return withoutCode(named(text))
    .replaceAll("허용 오차", "단수차이 허용 범위")
    .replaceAll("모델이 이은", "AI가 연결한")
    .replaceAll("모델이 ", "AI가 ")
    .replaceAll("모델의 ", "AI의 ")
    .replace(/(?:(?:공시|보고서) 본문|(?<!재무제표 )본문(?=의 재무제표|의 표| 재무제표|을 읽지))([은이을과](?= ))?/g, (_, particle?: string) => report + (particle ? OPEN[particle] : ""))
    .replace(/(?<!재무제표 )본문/g, "재무제표 본문")
    .replace(/^보고서와 /, `${report}와 `)
    .replace(/\d{4}-\d\d-\d\d(?:~\d{4}-\d\d-\d\d)?/g, (period) => periodText(period, fiscal));
}

/** 띄어 쓴 이름을 붙이고, 줄과 열은 ">"로 잇는다. 예: "주석 6 소 계 / 당 기 말"은 "주석 6 소계 > 당기말" */
function lineLabel(text: string): string {
  if (!/^주석 [\d.-]+ /.test(text)) return named(text);
  return text
    .split(" / ")
    .map((part) => part.replace(/(?<=^| )[가-힣](?: [가-힣])+(?= |$)/g, (letters) => letters.replaceAll(" ", "")))
    .join(" > ");
}

/** 기재정정처럼 앞에 붙은 말을 뺀 보고서의 종류. */
function reportKind(report: string | null): string {
  return report?.match(/(?:사업|반기|분기)보고서/)?.[0] ?? "사업보고서";
}

const TEXTS = new Set(["reason", "note", "statement", "bodyProblem"]);
const NAMES = new Set(["account", "missing", "items", "target", "link"]);

function convert(value: unknown, key: string, fiscal: Fiscal): unknown {
  if (Array.isArray(value)) return value.map((item) => convert(item, key, fiscal));
  if (typeof value === "string") {
    if (TEXTS.has(key)) return plainText(value, fiscal);
    if (NAMES.has(key)) return named(value);
    return key === "label" ? lineLabel(value) : value;
  }
  if (value === null || typeof value !== "object") return value;
  const found = value as Record<string, unknown>;
  const changed = Object.fromEntries(Object.entries(found).map(([name, item]) => [name, convert(item, name, fiscal)]));
  if (typeof found.file === "string") changed.source = documentName(found.file, reportKind(fiscal.report));
  if (typeof found.period === "string") changed.periodName = periodText(found.period, fiscal);
  return changed;
}

export function present(result: Result): Result {
  const shown = convert(result, "", result) as Result;
  return shown.details ? { ...shown, details: withRelated(shown.details, shown.issues) } : shown;
}

/** 따로 읽은 목록. 이미 바꾼 결과의 보고서와 사업연도로 바꾼다. */
export function presentDetails(details: Details, result: Result): Details {
  return withRelated(convert(details, "", result) as Details, result.issues);
}

const yearOf = (periodName: string) => Number(/\d{4}/.exec(periodName)?.[0] ?? 0);

type Related = NonNullable<DetailItem["related"]>;

/** 검증하지 못한 항목마다 같은 계정을 다른 방법으로 비교한 결과를 붙인다. */
function withRelated(details: Details, issues: Issue[]): Details {
  const accounts = new Map<string, Related>();
  const put = ({ concept, scope, rule, verdict }: Pick<Issue, "concept" | "rule" | "verdict"> & { scope?: string | null }, period = "") => {
    if (!concept) return;
    const account = `${concept} ${scope}`;
    const found = accounts.get(account) ?? [];
    accounts.set(account, found);
    const same = found.find((one) => one.rule === rule && one.verdict === verdict);
    if (!same) found.push({ rule, verdict, periods: period ? [period] : [] });
    else if (period && !same.periods.includes(period)) same.periods.push(period);
  };
  for (const issue of issues) {
    // 지적의 뒤에 붙은 기간은 맞은 것이고, 목록에도 있다.
    for (const { verdict, periodName } of issue.periods) if (verdict !== "일치") put(issue, periodName);
  }
  for (const item of details.items) if (item.verdict === "일치") put(item, item.periodName);
  for (const { periods } of [...accounts.values()].flat()) periods.sort((a, b) => yearOf(b) - yearOf(a));
  return {
    ...details,
    items: details.items.map((item) =>
      item.verdict === "검증 불가" ? { ...item, related: accounts.get(`${item.concept} ${item.scope}`) } : item,
    ),
  };
}
