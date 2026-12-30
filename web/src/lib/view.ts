import type { Verification } from "./api";
import { commonUnit, formatAmount, PERCENT, type Unit, withoutSign } from "./amount";
import type { Cause, Column, Comparison, Group, Issue, Line, Result, Verdict } from "./result";
import { family, ruleText } from "./rules";

/** 결과 JSON을 화면의 글로 바꾼다. 판정과 금액은 옮기기만 하고 새로 계산하지 않는다. */

export const VERDICT_CLASS: Record<Verdict, string> = {
  일치: "",
  오류: "v v-e",
  "불일치 가능성": "v v-p",
  "검토 필요": "v v-r",
  "검증 불가": "v v-n",
};

export const GROUP_NAME: Record<Group, string> = {
  "금액 의심": "금액 불일치",
  "XBRL 입력 문제": "XBRL 태깅",
  "확인 필요": "차이 사유 확인",
};

const CAUSE_NAME: Record<Cause, string> = {
  금액: "금액 불일치",
  단위: "표시 단위 착오",
  "연결·별도": "연결·별도 금액 혼입",
  부호: "부호 반대",
  계산식: "계산식 오류",
  "이름·열": "계정 이름이나 열이 어긋남",
  "XBRL 값": "XBRL 금액이 본문과 다름",
  "범위·표시 차이": "포함한 계정이 다를 수 있음",
  기간: "유효기간 확인",
};

const AI_CAUSE_NAME: Record<string, string> = {
  "전기 수치 복사": "전기 금액 기재",
  "부호 오류": "부호 반대",
  "잘못된 계산식": "계산식 오류",
  "연결·별도 혼용": "연결·별도 금액 혼입",
  "항목 이름을 잘못 붙임": "계정 이름 착오",
  "다른 항목 금액을 옮겨 적음": "다른 계정 금액 기재",
  "금액 빠뜨림": "금액 누락",
};

// ── 결과 요약 ─────────────────────────────────────────────

export function summary({ counts }: Result) {
  return {
    compared: counts.consistent + counts.issues + counts.unverifiable,
    consistent: counts.consistent,
    errors: counts.errors,
    others: counts.issues - counts.errors,
    unverifiable: counts.unverifiable,
  };
}

export interface Tick {
  kind: "consistent" | "error" | "other" | "unverifiable";
  size: number;
}

const MAX_TICKS = 210;

/** 막대의 눈금. 비교가 많으면 일치와 검증 불가만 같은 비율로 줄인다. */
export function barTicks(result: Result): Tick[] {
  const { consistent, errors, others, unverifiable } = summary(result);
  const scale = Math.min(1, MAX_TICKS / Math.max(1, consistent + unverifiable));
  const plain = Math.ceil(consistent * scale);
  const found = errors + others;
  const ticks: Tick[] = Array.from({ length: plain }, () => ({ kind: "consistent", size: 1 }));
  for (let i = 0; i < found; i++) {
    const place = Math.round(((i + 0.5) * plain) / found) + i;
    ticks.splice(place, 0, { kind: i < errors ? "error" : "other", size: 1 });
  }
  if (unverifiable) {
    ticks.push({ kind: "unverifiable", size: Math.max(2, Math.round(unverifiable * scale)) });
  }
  return ticks;
}

export function groupIssues(issues: Issue[]): { name: string; issues: Issue[] }[] {
  return Object.entries(GROUP_NAME)
    .map(([group, name]) => ({ name, issues: issues.filter((issue) => issue.group === group) }))
    .filter((group) => group.issues.length > 0);
}

/** 이 보고서에서 비교할 것이 없었던 규칙의 이름. */
export function unusedRules(result: Result): string[] {
  const used = new Set(
    [
      ...result.consistent.map((row) => row.rule),
      ...result.unverifiable.map((row) => row.rule),
      ...result.issues.map((issue) => issue.rule),
    ].map(family),
  );
  const names = result.rules.filter((rule) => !used.has(family(rule.id))).map((rule) => ruleText(rule.id).name);
  return [...new Set(names)];
}

// ── 기간 ──────────────────────────────────────────────────

function dayText(date: string, sinceYear?: string): string {
  const [year = "", month, day] = date.split("-");
  const rest = `${Number(month)}. ${Number(day)}.`;
  return year === sinceYear ? rest : `${year}. ${rest}`;
}

export function periodText(period: string | null): string {
  if (!period) return "";
  const [start = "", end] = period.split("~");
  const year = start.slice(0, 4);
  if (!end) return start.endsWith("-12-31") ? `${year}년 말` : dayText(start);
  if (start === `${year}-01-01` && end === `${year}-12-31`) return `${year}년`;
  return `${dayText(start)} ~ ${dayText(end, year)}`;
}

function endOf(comparison: Comparison): string {
  return comparison.period?.split("~").at(-1) ?? "";
}

/** 화면에 크게 보일 기간. 어긋난 기간 가운데 가장 최근이다. */
export function shownPeriod(issue: Issue, end?: string): Comparison {
  const wrong = issue.periods.filter((p) => p.verdict !== "일치").toSorted((a, b) => endOf(b).localeCompare(endOf(a)));
  return wrong.find((p) => endOf(p) === end) ?? wrong[0] ?? issue.periods[0]!;
}

// ── 지적 하나 ─────────────────────────────────────────────

export interface CauseView {
  /** 원인을 정하지 못했으면 null. */
  name: string | null;
  /** AI가 낸 원인인지. */
  estimated: boolean;
  note: string;
}

export function causeOf(issue: Issue): CauseView {
  const { explanation, cause, kind } = issue;
  if (explanation?.cause && explanation.state === "가능한 원인") {
    const name = AI_CAUSE_NAME[explanation.cause] ?? explanation.cause;
    const note = [explanation.label && `추정한 계정: ${explanation.label}`, explanation.note].filter(Boolean);
    return { name, estimated: true, note: note.join(". ") };
  }
  // 합계가 맞지 않는다는 것만으로는 어느 금액이 왜 틀렸는지 알 수 없다.
  if (kind === "sum" && cause === "금액") {
    return { name: null, estimated: false, note: "부호 반대 등 코드로 확인하는 원인에 해당하지 않음" };
  }
  return { name: CAUSE_NAME[cause] ?? cause, estimated: false, note: "" };
}

export interface Matching {
  text: string;
  mark: "AI 매칭" | "AI 선택" | null;
  note: string;
}

/** AI가 이은 계정에 붙이는 설명. */
export const MATCHED_NOTE = "계정명을 보고 AI가 연결. 금액 비교에는 AI를 쓰지 않음";

export function matchingOf(issue: Issue): Matching {
  if (issue.link) {
    return {
      text: `${issue.account}, ${issue.link.target}`,
      mark: "AI 매칭",
      note: MATCHED_NOTE,
    };
  }
  const chosen = issue.explanation?.coverage;
  if (chosen) {
    return { text: chosen.note, mark: "AI 선택", note: "더할 계정을 AI가 고르고, 합계는 코드로 확인" };
  }
  if (issue.periods[0]?.noteTable) return { text: "회사가 XBRL 주석에 적은 구분을 따름", mark: null, note: "" };
  return { text: issue.coverage?.note || ruleText(issue.rule).matching, mark: null, note: "" };
}

/** 대조표의 금액 위에 붙이는 짧은 표시. */
export function cellTag(issue: Issue): string {
  return matchingOf(issue).mark ?? { 부호: "부호", 계산식: "계산식", 단위: "단위" }[issue.cause as string] ?? "";
}

export interface Step {
  label: string;
  value: string;
  sign: "" | "+" | "−" | "=" | "÷";
  kind: "part" | "total" | "compared";
}

export interface DocumentView {
  name: string;
  file: string;
  lines: string;
  columns: string[];
  rows: { label: string; values: string[]; marked: boolean }[];
}

export interface IssueView {
  name: string;
  where: string;
  why: string;
  reason: string;
  sides: [string, string];
  reported: string;
  computed: string;
  difference: string;
  tolerance: string;
  unit: Unit["name"];
  steps: Step[];
  /** 숫자 대신 보일 계산식. */
  expression: string | null;
  documents: DocumentView[];
  cause: CauseView;
  matching: Matching;
  log: [string, string][];
}

export function describeIssue(issue: Issue): IssueView {
  const shown = shownPeriod(issue);
  const unit = unitOf(issue);
  const sides = sidesOf(issue, shown);
  // 날수는 금액처럼 견주면 뜻이 드러나지 않아 숫자 대신 계산식을 보인다.
  const days = issue.kind === "days";
  const amount = (value: string | null) => (value === null || days ? "" : formatAmount(value, unit));
  const reported = amount(shown.reported);
  const computed = amount(shown.computed);
  const difference = amount(shown.difference && withoutSign(shown.difference));
  const cause = causeOf(issue);
  const matching = matchingOf(issue);
  const documents = documentsOf(issue, shown, sides, unit);
  const others = issue.periods.filter((p) => p !== shown);
  const signed = computed.startsWith("−") ? `(${computed})` : computed;
  const log: [string, string][] = [
    ["자료 조회", documents.map((d) => d.name).join(", ")],
    ["계정 매칭", matching.mark ? `${matching.mark}. ${matching.text}` : matching.text],
    days ? ["날짜 계산", shown.expression ?? ""] : ["금액 비교", `${reported} − ${signed} = ${amount(shown.difference)}`],
    ["다른 기간", counted(others.map((p) => [periodText(p.period), p.noteTable, p.verdict].filter(Boolean).join(" ")))],
    ["원인 분석", cause.name ? (cause.estimated ? `AI 추정: ${cause.name}` : cause.name) : "원인 미확인"],
    ["판정", issue.verdict],
  ];
  return {
    // 한 줄에 유효기간만 이어 적은 인증에는 이름이 없다.
    name: issue.kind === "ratio" ? ruleText(issue.rule).name : issue.account || ruleText(issue.rule).name,
    where: issue.kind === "ratio" || days ? `${issue.statement}, ${shown.lines[0]?.line}행` : [issue.scope, periodText(shown.period), shown.noteTable].filter(Boolean).join(", "),
    why: shown.reason.split(". ")[0]!,
    reason: shown.reason,
    sides,
    reported,
    computed,
    difference,
    tolerance: amount(shown.tolerance),
    unit: unit.name,
    steps: days ? [] : stepsOf(issue, shown, sides, amount),
    expression: days ? shown.expression : null,
    documents,
    cause,
    matching,
    log: log.filter(([, text]) => text),
  };
}

/** 같은 글은 한 번만 적고 수를 붙인다. */
function counted(texts: string[]): string {
  const unique = [...new Set(texts)];
  return unique.map((text) => [text, texts.filter((t) => t === text).length]).map(([text, n]) => (n === 1 ? text : `${text} ${n}건`)).join(", ");
}

function unitOf(issue: Issue): Unit {
  if (issue.kind === "ratio") return PERCENT;
  return commonUnit(
    issue.periods.flatMap((p) => [p.reported, p.computed, ...p.lines.map((line) => line.value)]),
  );
}

function sidesOf(issue: Issue, shown: Comparison): [string, string] {
  const [first, second] = ruleText(issue.rule).sides;
  if (shown.noteTable) return [first, isSplit(shown) ? "주석 세부 합계" : "주석 공시금액"];
  // "주석 12 무형자산 / 당기말"에서 "주석 12"
  const note = shown.lines[1]?.label.match(/^주석 [\d.-]+/)?.[0];
  return [first, second === "주석" && note ? note : second];
}

/** 더한 금액이 둘 이상인지. 주석에는 본문 금액을 그대로 다시 적은 표도 있다. */
function isSplit(shown: Comparison): boolean {
  return !shown.noteTable || shown.lines.length > 2;
}

function stepsOf(
  issue: Issue,
  shown: Comparison,
  sides: [string, string],
  amount: (value: string | null) => string,
): Step[] {
  if (issue.kind === "ratio") {
    const [, part, whole] = shown.lines;
    return [
      { label: ratioLabel(part), value: formatAmount(part?.value ?? ""), sign: "", kind: "part" },
      { label: ratioLabel(whole), value: formatAmount(whole?.value ?? ""), sign: "÷", kind: "part" },
      { label: sides[1], value: `${amount(shown.computed)}%`, sign: "=", kind: "total" },
      { label: sides[0], value: `${amount(shown.reported)}%`, sign: "", kind: "compared" },
    ];
  }
  if (issue.kind === "sum" && isSplit(shown)) {
    const parts = shown.lines.slice(1).map((line, index): Step => {
      const minus = line.weight.startsWith("-");
      return { label: line.label, value: amount(line.value), sign: minus ? "−" : index ? "+" : "", kind: "part" };
    });
    return [
      ...parts,
      { label: sides[1], value: amount(shown.computed), sign: "=", kind: "total" },
      { label: sides[0], value: amount(shown.reported), sign: "", kind: "compared" },
    ];
  }
  return [
    { label: sides[0], value: amount(shown.reported), sign: "", kind: "part" },
    { label: sides[1], value: amount(shown.computed), sign: "", kind: "compared" },
  ];
}

/** 열 이름 "투자현황_정보보호부문 투자액(B)"에서 묶음 이름을 뗀다. */
export function ratioLabel(line: Line | undefined): string {
  return line?.label.split("_").at(-1) ?? "";
}

// ── 공시 원문 ─────────────────────────────────────────────

export function documentName(file: string): string {
  if (file.endsWith(".xbrl")) return "XBRL";
  // 공시 전 파일은 이름이 늘 같아 검증 코드가 앞에 종류를 붙인다.
  if (file.endsWith("_00761.xml") || file.startsWith("연결감사보고서 ")) return "연결감사보고서";
  if (file.endsWith("_00760.xml") || file.startsWith("감사보고서 ")) return "감사보고서";
  return file.endsWith(".xml") ? "공시 본문" : "공시 파일";
}

/** 근거가 된 줄을 서류마다 모아 기간을 열로 놓는다. 크게 보인 기간이 맨 앞이다. */
function documentsOf(issue: Issue, shown: Comparison, sides: [string, string], unit: Unit): DocumentView[] {
  // 같은 기간을 주석 표 여럿과 비교했으면 크게 보인 것과 같은 표에서 같은 줄이 가장 많은 것만 놓는다.
  const labels = new Set(shown.lines.map((line) => line.label));
  const alike = (p: Comparison) => p.lines.filter((line) => labels.has(line.label)).length;
  const others = issue.periods
    .filter((p) => p !== shown && (!p.noteTable || (p.noteTable === shown.noteTable && p.period !== shown.period)))
    .sort((a, b) => endOf(b).localeCompare(endOf(a)) || (a.noteTable ? alike(b) - alike(a) : 0))
    .filter((p, index, sorted) => !p.noteTable || p.period !== sorted[index - 1]?.period);
  const periods = [shown, ...others.slice(0, 2)];
  const documents = new Map<string, { rows: Map<string, DocumentView["rows"][number]>; lines: Set<number> }>();

  const put = (line: Line, label: string, column: number, marked: boolean, value: string) => {
    const document = documents.get(line.file) ?? { rows: new Map(), lines: new Set() };
    documents.set(line.file, document);
    const row = document.rows.get(label) ?? { label, values: periods.map(() => ""), marked: false };
    document.rows.set(label, row);
    row.values[column] ||= value;
    row.marked ||= marked;
    if (periods[column] === shown) document.lines.add(line.line);
  };

  periods.forEach((period, column) => {
    const [first, second] = period.lines;
    const sameFile = issue.kind === "pair" && first?.file === second?.file;
    period.lines.forEach((line, index) => {
      const compared = issue.kind === "pair" ? index < 2 : index === 0;
      const label = issue.kind === "ratio" ? ratioLabel(line) : line.label.replace(/^감사보고서 /, "");
      const value = issue.kind === "days" ? "" : formatAmount(line.value, issue.kind === "ratio" && index ? undefined : unit);
      put(line, sameFile && index < 2 ? `${sides[index]} ${label}` : label, column, compared, value);
    });
  });
  const covered = issue.explanation?.coverage ?? issue.coverage;
  for (const line of covered?.lines ?? []) {
    put(line, line.label, periods.indexOf(shown), true, formatAmount(line.value, unit));
  }

  return [...documents].map(([file, { rows, lines }]) => {
    // 이 서류에서 읽지 않은 기간은 뺀다.
    const read = periods.map((_, column) => [...rows.values()].some((row) => row.values[column]));
    return {
      name: documentName(file),
      file,
      lines: linesText([...lines].sort((a, b) => a - b)),
      columns: periods.map((p) => periodText(p.period) || "금액").filter((_, column) => read[column]),
      rows: [...rows.values()].map((row) => ({ ...row, values: row.values.filter((_, column) => read[column]) })),
    };
  });
}

const SHOWN_LINES = 4;

function linesText(lines: number[]): string {
  if (!lines.length) return "";
  const rest = lines.length - SHOWN_LINES;
  return `${lines.slice(0, SHOWN_LINES).join(", ")}행${rest > 0 ? ` 외 ${rest}곳` : ""}`;
}

// ── 대조표 ────────────────────────────────────────────────

export const COLUMNS: { key: Column; name: string; short: string }[] = [
  { key: "sum", name: "합계 검산", short: "합계" },
  { key: "cross", name: "재무제표 간", short: "표 간" },
  { key: "audited", name: "감사보고서", short: "감사" },
  { key: "note", name: "주석", short: "주석" },
  { key: "xbrl", name: "XBRL", short: "XBRL" },
];

export const SHORT_VERDICT: Record<string, string> = {
  오류: "오류",
  "불일치 가능성": "가능성",
  "검토 필요": "검토",
};

/** 예: "2025 사업보고서" */
export function reportName(result: Result): string {
  const year = result.period?.split("~").at(-1)?.slice(0, 4);
  return [year, result.report].filter(Boolean).join(" ");
}

// ── 검증 요청 ─────────────────────────────────────────────

export const CODE_ONLY = "규칙과 계산으로만 검증한 결과입니다. AI 분석은 수행되지 않았습니다.";

export const VERIFY_STEPS = ["순서 대기", "공시 자료 내려받기", "금액 비교", "AI 분석"];

/** 지금 하는 일의 VERIFY_STEPS 자리. */
export function stepOf({ stage, step }: Pick<Verification, "stage" | "step">): number {
  if (stage === "MODEL") return 3;
  return step === "VERIFY" ? 2 : step === "FETCH" ? 1 : 0;
}

export function dateText(time: string): string {
  return new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", year: "numeric", month: "numeric", day: "numeric" }).format(new Date(time));
}

/** AI 분석을 기다리거나 하고 있는 동안 결과 위에 보이는 말. */
export function modelProgress(
  item: Pick<Verification, "stage" | "state" | "modelQuestions" | "modelAsked" | "ahead" | "secondsLeft">,
  closing = "화면을 닫아도 계속됩니다",
): string {
  const left = item.secondsLeft === null ? null : `약 ${Math.max(1, Math.ceil(item.secondsLeft / 60))}분`;
  if (item.stage === "MODEL" && item.state === "QUEUED" && item.ahead)
    return `AI 분석 대기 중. 앞에 ${item.ahead}건이 있${left ? `으며 ${left} 뒤에 시작할 것으로 예상됩니다` : "습니다"}.`;
  const done = item.state === "RUNNING" && item.modelQuestions ? ` 질문 ${item.modelQuestions}개 중 ${item.modelAsked ?? 0}개 완료${left ? `, ${left} 남음` : ""}.` : "";
  return `AI 분석 중.${done} AI 서버가 붐비면 한 시간 넘게 걸릴 수 있으며, ${closing}.`;
}

/** 다른 이름으로 적혀 있을 수 있어 AI가 찾아볼 계정과목. */
export interface Unmatched {
  place: string;
  /** 앞의 몇 개. 나머지는 검증 불가 탭에 있다. */
  names: string[];
  count: number;
}

/** 까닭은 규칙 엔진(audited_amount.py, note_amount.py)이 적는 글과 같아야 한다. */
export function unmatchedOf(result: Result): Unmatched | null {
  const reasons = { 감사보고서: "감사보고서에서 같은 항목을 찾지 못함", 주석: "같은 금액이 실린 주석 표를 찾지 못함" };
  for (const [place, reason] of Object.entries(reasons)) {
    if (place === "주석" && result.asksNotes === false) continue;
    const row = result.unverifiable.find((found) => found.reason === reason);
    if (row) return { place, names: row.items.slice(0, 3), count: row.count };
  }
  return null;
}
