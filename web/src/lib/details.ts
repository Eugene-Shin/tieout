import { commonUnit, formatAmount, withoutSign } from "./amount";
import type { DetailItem, Line } from "./result";
import { ruleText } from "./rules";
import { documentName, periodText, ratioLabel } from "./view";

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
  if (item.noteTable) notes.push(item.noteTable);
  if (item.link) notes.push(`AI가 이은 이름: ${item.link}`);
  if (item.difference && item.difference !== "0" && item.tolerance) {
    const size = isRatio ? "%p" : unit.name;
    const text = (value: string) => formatAmount(withoutSign(value), isRatio ? undefined : unit);
    notes.push(`차이 ${text(item.difference)}${size}, 허용하는 단수차이 ±${text(item.tolerance)}${size}`);
  }
  return { heading: isRatio ? "항목" : "자료", unit: isRatio ? "원, %" : unit.name, rows, expression: null, notes };
}

function describeUnverified(item: DetailItem): ItemView {
  const amounts = item.amounts ?? [];
  const unit = commonUnit(amounts.map((amount) => amount.value));
  const notes = [];
  if (item.missing?.length) notes.push(`공시에 없는 항목: ${item.missing.join(", ")}`);
  if (!amounts.length) notes.push("비교할 금액을 읽지 못했습니다.");
  return {
    heading: "기간",
    unit: unit.name,
    rows: amounts.map((amount) => ({
      label: periodText(amount.period),
      name: "",
      value: formatAmount(amount.value, unit),
      place: placeOf(amount),
      file: amount.file,
      marked: false,
    })),
    expression: null,
    notes,
  };
}

/** 예: "공시 본문 8,347행" */
export function placeOf({ file, line }: { file: string; line: number }): string {
  return `${documentName(file)} ${line.toLocaleString("en-US")}행`;
}

/** 어느 표의 어느 기간인지. 예: "연결 재무상태표, 2025년 말" */
export function itemPlace(item: DetailItem): string {
  const statement = item.statement.replace(/^\[[^\]]*\]\s*/, "").replace(/ - (연결|별도)$/, "");
  const scope = item.scope && !statement.startsWith(item.scope) ? `${item.scope} ` : "";
  return [scope + statement, periodText(item.period ?? null)].filter(Boolean).join(", ");
}

/** 목록의 한 줄에 보일 금액. */
export function latestAmount(item: DetailItem): string | null {
  if (item.kind === "ratio" || item.kind === "days") return null;
  return item.reported ?? item.amounts?.[0]?.value ?? null;
}

const plain = (text: string) => text.normalize("NFKC").replace(/\s/g, "").toLowerCase();

export function matches(item: DetailItem, text: string): boolean {
  return plain(item.account).includes(plain(text));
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
