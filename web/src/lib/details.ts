import { commonUnit, formatAmount, withoutSign } from "./amount";
import type { DetailItem, Line } from "./result";
import { ruleText } from "./rules";
import { documentName, periodText, ratioLabel, withoutCode } from "./view";

/** 일치했거나 검증하지 못한 비교 하나를 화면의 글로 바꾼다. 판정과 금액은 옮기기만 한다. */
export interface ItemView {
  heading: string;
  unit: string;
  rows: { label: string; name: string; value: string; place: string; file: string; marked: boolean }[];
  expression: string | null;
  notes: string[];
}

export function describeItem(item: DetailItem): ItemView {
  if (item.verdict === "검증 불가") return describeUnverified(item);
  if (item.kind === "days") {
    const places = (item.lines ?? []).map((line) => `${line.label} ${placeOf(line)}`);
    return { heading: "", unit: "원", rows: [], expression: item.expression ?? null, notes: places };
  }
  const lines = item.lines ?? [];
  const isRatio = item.kind === "ratio";
  const unit = commonUnit(isRatio ? [] : [item.reported ?? null, item.computed ?? null, ...lines.map((line) => line.value)]);
  const [first, second] = ruleText(item.rule).sides;
  const percent = (value: string) => `${formatAmount(value)}%`;
  const row = (line: Line, index: number) => {
    const isWhole = index === 0;
    const minus = line.weight.startsWith("-");
    return {
      label: isWhole ? first : item.kind === "pair" && index === 1 ? second : isRatio ? ratioLabel(line) : line.label,
      name: isRatio || (item.kind !== "pair" && !isWhole) || index > 1 ? "" : line.label,
      value: isRatio && isWhole ? percent(line.value) : (item.kind === "sum" && minus ? "(−) " : "") + formatAmount(line.value, isRatio ? undefined : unit),
      place: placeOf(line),
      file: line.file,
      marked: isWhole || (item.kind === "pair" && index === 1),
    };
  };
  const rows = lines.map(row);
  // 더하거나 나누어 구한 값은 원문에 없어 위치가 없다.
  if (item.kind !== "pair" && item.computed !== undefined && lines.length !== 2) {
    const value = isRatio ? percent(item.computed) : formatAmount(item.computed, unit);
    rows.push({ label: item.noteTable ? "주석 세부 합계" : second, name: "", value, place: "계산", file: "", marked: true });
  }
  const notes = [];
  if (item.noteTable) notes.push(withoutCode(item.noteTable));
  if (item.link) notes.push(`AI가 연결한 이름: ${item.link}`);
  if (item.difference && item.difference !== "0" && item.tolerance) {
    const size = isRatio ? "%p" : "원";
    notes.push(`차이 ${formatAmount(withoutSign(item.difference))}${size}, 단수차이 ±${formatAmount(item.tolerance)}${size} 허용`);
  }
  return { heading: isRatio ? "항목" : "자료", unit: isRatio ? "원, %" : unit.name, rows, expression: null, notes };
}

function describeUnverified(item: DetailItem): ItemView {
  const notes = item.missing?.length ? [`공시에 없는 항목: ${item.missing.join(", ")}`] : [];
  const isSum = item.kind === "sum" && Boolean(item.lines?.length);
  // 규칙의 "당기 기초"라는 말은 앞 기간에 맞지 않는다.
  const isOpening = item.rule.startsWith("opening-");
  const { sides } = ruleText(item.rule);
  // 이 비교에서 읽은 금액이 있으면 그것을, 없으면 다른 비교에서 읽은 같은 계정의 금액을 보인다.
  const found = (item.parts ?? [item]).flatMap((part) =>
    part.lines?.length
      ? part.lines.map((line, index) => ({ ...line, label: isSum ? line.label : openingOf(part, itemPeriod(part)), name: isSum || isOpening ? "" : sides[index] ?? line.label }))
      : (part.amounts ?? []).map((amount) => ({ ...amount, weight: "1", label: openingOf(part, amount.periodName ?? periodText(amount.period)), name: "" })),
  );
  const unit = commonUnit(found.map(({ value }) => value));
  return {
    heading: isSum ? "세부 계정" : "기간",
    unit: unit.name,
    rows: found.map(({ label, name, value, weight, file, ...place }) => ({
      label,
      name,
      value: (isSum && weight.startsWith("-") ? "(−) " : "") + formatAmount(value, unit),
      place: placeOf({ file, ...place }),
      file,
      marked: false,
    })),
    expression: null,
    notes,
  };
}

/** 같은 주석의 표를 한 줄로 모은다. 예: ["주석 5 범주별 금융상품", "사업보고서 7,965행, 8,133행"] */
export function tablesOf(item: DetailItem): [string, string][] {
  const groups = new Map<string, string>();
  for (const table of item.tables ?? []) {
    const found = groups.get(table.label);
    // 같은 주석의 표는 절이 모두 같아 한 번만 적는다.
    if (!found) groups.set(table.label, placeOf(table));
    else if (!table.section) groups.set(table.label, `${found}, ${table.line.toLocaleString("en-US")}행`);
  }
  return [...groups];
}

/** 기초 금액은 XBRL에 그 기간의 말일로 적혀 있다. 예: "당기말(2025.12.31)" → "당기(2025년) 기초" */
function openingOf(item: DetailItem, period: string): string {
  if (!item.rule.startsWith("opening-")) return period;
  return `${period.replace(/말\((\d{4})\.\d{1,2}\.\d{1,2}\)/, "($1년)")} 기초`;
}

/** 예: "사업보고서 > 4-3. 자본변동표". DART 화면에는 줄 번호가 없어 절을 모를 때만 적는다. */
export function placeOf({ file, line, source, section }: { file: string; line: number; source?: string; section?: string }): string {
  const name = source ?? documentName(file);
  return section ? `${name} > ${section}` : `${name} ${line.toLocaleString("en-US")}행`;
}

/** 역할 번호와 겹치는 범위를 뺀 표의 이름. 예: "재무상태표, 유동/비유동법" */
export function statementName(statement: string): string {
  return withoutCode(statement).replace(/ - (연결|별도)$/, "");
}

export const itemPeriod = (item: DetailItem) => item.periodName ?? periodText(item.period ?? null);

/** 어느 표의 어느 기간인지. 예: "연결 재무상태표, 당기말(2025.12.31)" */
export function itemPlace(item: DetailItem): string {
  const statement = statementName(item.statement);
  const scope = item.scope && !statement.startsWith(item.scope) ? `${item.scope} ` : "";
  return [scope + statement, itemPeriod(item)].filter(Boolean).join(", ");
}

/** 목록의 한 줄에 보일 금액. */
export function latestAmount(item: DetailItem): string | null {
  if (item.kind === "ratio" || item.kind === "days") return null;
  return item.reported ?? (item.kind === "pair" ? item.lines?.[0]?.value : null) ?? item.amounts?.[0]?.value ?? null;
}

const plain = (text: string) => text.normalize("NFKC").replace(/\s/g, "").toLowerCase();

export function matches(item: DetailItem, text: string): boolean {
  return plain(item.account).includes(plain(text));
}

/** 같은 항목을 같은 사유로 검증하지 못한 기간들을 한 줄로 묶는다. */
export function foldPeriods(items: DetailItem[]): DetailItem[] {
  const groups = new Map<string, DetailItem[]>();
  for (const item of items) {
    const key = JSON.stringify([item.rule, item.concept, item.account, item.statement, item.scope, item.reason, item.missing]);
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return [...groups.values()].flatMap((group) => {
    // 최근 기간의 금액이 목록에 보이게 한다.
    const recent = group.toSorted((a, b) => (b.period ?? "").localeCompare(a.period ?? ""));
    const [first] = recent;
    // 기간이 겹치면 유동과 비유동의 "리스부채"처럼 이름만 같은 다른 계정이다.
    const isOne = new Set(group.map((item) => item.period)).size === group.length;
    // 합계 계산은 기간마다 세부 계정이 따로 있어 묶지 않는다.
    if (!first || group.length === 1 || !isOne || first.kind === "sum") return group;
    return [{ ...first, periodName: recent.map(itemPeriod).join(", "), parts: recent }];
  });
}

/** 규칙의 이름마다 묶어 많은 것부터 늘어놓는다. */
export function byRule(items: DetailItem[]): [string, DetailItem[]][] {
  const groups = new Map<string, DetailItem[]>();
  for (const item of items) {
    const { name } = ruleText(item.rule);
    const group = groups.get(name);
    if (group) group.push(item);
    else groups.set(name, [item]);
  }
  return [...groups].sort(([, a], [, b]) => b.length - a.length);
}
