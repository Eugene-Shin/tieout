import { itemPeriod, placeOf, statementName, tablesOf } from "./details";
import type { DetailItem, Details, Line, Result } from "./result";
import { type CatalogRule, ruleText } from "./rules";
import { adviceOf, relatedText } from "./unverified";
import { causeOf, dateText, describeIssue, GROUP_NAME, MATCHED_NOTE, pathOf, periodText, reportName, shownPeriod, summary } from "./view";
import type { Cell, Sheet } from "./xlsx";
import { formatAmount, withoutSign } from "./amount";

export interface WorkbookInfo {
  company: string;
  rceptNo: string | null;
  /** 검증한 때. 저장하지 않는 결과는 파일을 만드는 때다. */
  verifiedAt?: string;
  rules: CatalogRule[];
  /** 일치와 검증 불가의 목록. 전에 저장한 결과에는 없다. */
  details?: Details;
}

/** 원문 한 줄의 주소는 DART에 없어 보고서를 열고, 줄은 위치 칸에 적는다. */
export const dartUrl = (rceptNo: string) => `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${rceptNo}`;

const number = (value: number | string): Cell => ({ number: String(value) });
const amount = (value: string | null | undefined): Cell => (value === null || value === undefined ? "" : number(value));

/** 결과를 엑셀의 표로 옮긴다. 금액은 원 단위로 적는다. */
export function resultWorkbook(result: Result, { company, rceptNo, verifiedAt, rules, details }: WorkbookInfo): Sheet[] {
  const counts = summary(result);
  const dart: Cell = rceptNo ? { link: dartUrl(rceptNo), text: "DART에서 원문 보기" } : "";
  const source = (id: string) => {
    const found = rules.find((rule) => rule.id === id)?.source;
    return found ? `${found.document} ${found.clause}`.trim() : "";
  };
  return [
    {
      name: "요약",
      widths: [16, 90],
      rows: [
        ["항목", "내용"],
        ...(company ? [["회사", company]] : []),
        ["보고서", reportName(result)],
        ...(result.period ? [["사업연도", periodText(result.period)]] : []),
        ...(rceptNo ? [["접수번호", rceptNo], ["원문", dart]] : []),
        ["검증일", dateText(verifiedAt ?? new Date().toISOString())],
        ["금액 단위", "원 (비율은 %)"],
        ["비교", number(counts.compared)],
        ["일치", number(counts.consistent)],
        ["지적사항", number(result.counts.issues)],
        ["검증 불가", number(counts.unverifiable)],
        ["AI 분석", result.model ? "포함" : "제외"],
        ["규칙 버전", versionsOf(result)],
        ["안내", "검증 결과는 회계감사 의견이나 투자 권유가 아닙니다."],
      ],
    },
    {
      name: "지적사항",
      isList: true,
      widths: [16, 16, 26, 11, 30, 24, 16, 20, 28, 16, 20, 28, 18, 7, 26, 22, 44, 60, 22],
      rows: [
        ["판정", "분류", "계정과목", "연결·별도", "재무제표", "기간", "비교 자료 1", "금액 1", "원문 위치 1", "비교 자료 2", "금액 2", "원문 위치 2", "차이", "단위", "원인", "규칙", "근거", "판정 이유", "DART 원문"],
        ...result.issues.map((issue): Cell[] => {
          const view = describeIssue(issue);
          const shown = shownPeriod(issue);
          const cause = causeOf(issue);
          const [first, ...rest] = shown.lines;
          const isAmount = !view.expression;
          return [
            issue.verdict,
            GROUP_NAME[issue.group],
            view.name,
            issue.scope ?? "",
            statementName(issue.statement),
            shown.periodName ?? periodText(shown.period),
            view.sides[0],
            amount(isAmount ? shown.reported : null),
            first ? placeOf(first) : "",
            view.sides[1],
            amount(isAmount ? shown.computed : null),
            placesOf(rest, issue.kind === "pair"),
            amount(isAmount ? shown.difference && withoutSign(shown.difference) : null),
            { ratio: "%", days: "", sum: "원", pair: "원" }[issue.kind],
            cause.name ? cause.name + (cause.estimated ? " (AI 추정)" : "") : "원인 미확인",
            ruleText(issue.rule).name,
            source(issue.rule),
            [view.reason, view.expression].filter(Boolean).join(". "),
            dart,
          ];
        }),
      ],
    },
    ...(result.matched?.length ? [matchedSheet(result.matched)] : []),
    ...(details
      ? [consistentSheet(details.items.filter((item) => item.verdict === "일치")), unverifiableSheet(details.items.filter((item) => item.verdict === "검증 불가"))]
      : [
          {
            name: "검증 불가",
            isList: true,
            widths: [24, 50, 8, 80],
            rows: [
              ["규칙", "사유", "건수", "항목"],
              ...result.unverifiable.map((row): Cell[] => [ruleText(row.rule).name, row.reason, number(row.count), row.items.join(", ")]),
            ],
          },
        ]),
  ];
}

/** 이 결과에 쓰인 규칙과 그 버전. */
function versionsOf(result: Result): string {
  const used = new Set([...result.consistent, ...result.unverifiable, ...result.issues].map((row) => row.rule));
  return result.rules.filter((rule) => used.has(rule.id)).map((rule) => `${ruleText(rule.id).name} v${rule.version}`).join(", ");
}

/** 견준 금액의 위치. 여럿을 더했으면 첫 줄과 나머지의 수를 적는다. */
function placesOf([first, ...more]: Line[], isPair: boolean): string {
  if (!first) return "";
  return placeOf(first) + (!isPair && more.length ? ` 외 ${more.length}곳` : "");
}

/** 비교한 기간마다 한 줄이다. 금액이 없는, 전에 저장한 결과는 항목마다 한 줄이다. */
function matchedSheet(matched: NonNullable<Result["matched"]>): Sheet {
  return {
    name: "AI 매칭",
    isList: true,
    widths: [28, 44, 11, 28, 24, 20, 20, 12, 24, 50],
    rows: [
      ["계정과목", "AI가 연결한 항목", "연결·별도", "재무제표", "기간", "재무제표 금액", "연결한 금액", "차이", "규칙", "안내"],
      ...matched.flatMap((row) =>
        (row.periods ?? [null]).map((found): Cell[] => [
          row.account,
          pathOf(row).join(" > "),
          row.scope ?? "",
          statementName(row.statement),
          found?.periodName ?? "",
          amount(found?.reported),
          amount(found?.computed),
          amount(found && withoutSign(found.difference)),
          ruleText(row.rule).name,
          `일치. ${MATCHED_NOTE}`,
        ]),
      ),
    ],
  };
}

function consistentSheet(items: DetailItem[]): Sheet {
  return {
    name: "일치",
    isList: true,
    widths: [24, 30, 11, 32, 24, 14, 20, 24, 14, 20, 30, 12, 24],
    rows: [
      ["규칙", "계정과목", "연결·별도", "재무제표", "기간", "비교 자료 1", "금액 1", "원문 위치 1", "비교 자료 2", "금액 2", "원문 위치 2", "차이", "AI가 연결한 항목"],
      ...items.map((item): Cell[] => {
        const [first, ...rest] = item.lines ?? [];
        const [side, other] = ruleText(item.rule).sides;
        const isAmount = item.kind !== "days";
        return [
          ruleText(item.rule).name,
          item.account,
          item.scope ?? "",
          statementName(item.statement),
          itemPeriod(item),
          side,
          amount(isAmount ? item.reported : null),
          first ? placeOf(first) : "",
          item.noteTable ? "주석" : other,
          amount(isAmount ? item.computed : null),
          placesOf(rest, item.kind === "pair"),
          amount(isAmount ? item.difference && withoutSign(item.difference) : null),
          item.link ?? "",
        ];
      }),
    ],
  };
}

/** 금액이 하나가 아닌 항목의 세부 계정이나 표. 금액은 화면과 달리 원 단위로 적는다. */
function placesIn(item: DetailItem): string[] {
  const parts = (item.lines ?? []).map((line) => `${line.label} ${line.weight.startsWith("-") ? "(−) " : ""}${formatAmount(line.value)}원, ${placeOf(line)}`);
  return [...parts, ...tablesOf(item).map(([name, places]) => `${name}, ${places}`)];
}

function unverifiableSheet(items: DetailItem[]): Sheet {
  return {
    name: "검증 불가",
    isList: true,
    widths: [24, 50, 30, 11, 32, 24, 20, 44, 40, 44, 60],
    rows: [
      ["규칙", "사유", "계정과목", "연결·별도", "재무제표", "기간", "재무제표 금액", "원문 위치", "공시에 없는 항목", "같은 계정의 다른 비교", "확인할 것"],
      ...items.map((item): Cell[] => {
        const latest = (item.kind === "pair" && item.lines?.[0]) || item.amounts?.[0];
        return [
          ruleText(item.rule).name,
          item.reason,
          item.account,
          item.scope ?? "",
          statementName(item.statement),
          (latest && "periodName" in latest && latest.periodName) || itemPeriod(item),
          amount(latest?.value),
          latest ? placeOf(latest) : placesIn(item).join("\n"),
          (item.missing ?? []).join(", "),
          relatedText(item).join("\n"),
          adviceOf(item).check,
        ];
      }),
    ],
  };
}
