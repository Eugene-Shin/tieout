import { itemPlace, placeOf } from "./details";
import type { DetailItem, Details, Result } from "./result";
import { type CatalogRule, ruleText } from "./rules";
import { causeOf, describeIssue, GROUP_NAME, MATCHED_NOTE, periodText, reportName, shownPeriod, summary } from "./view";
import type { Cell, Sheet } from "./xlsx";
import { withoutSign } from "./amount";

export interface WorkbookInfo {
  company: string;
  rceptNo: string | null;
  rules: CatalogRule[];
  /** 일치와 검증 불가의 목록. 전에 저장한 결과에는 없다. */
  details?: Details;
}

/** 결과를 엑셀의 표로 옮긴다. 금액은 원 단위로 적는다. */
export function resultWorkbook(result: Result, { company, rceptNo, rules, details }: WorkbookInfo): Sheet[] {
  const counts = summary(result);
  const number = (value: number | string): Cell => ({ number: String(value) });
  const amount = (value: string | null): Cell => (value === null ? "" : number(value));
  const source = (id: string) => {
    const found = rules.find((rule) => rule.id === id)?.source;
    return found ? `${found.document} ${found.clause}`.trim() : "";
  };
  return [
    {
      name: "요약",
      widths: [16, 60],
      rows: [
        ["항목", "내용"],
        ...(company ? [["회사", company]] : []),
        ["보고서", reportName(result)],
        ...(rceptNo ? [["접수번호", rceptNo]] : []),
        ["비교", number(counts.compared)],
        ["일치", number(counts.consistent)],
        ["지적사항", number(result.counts.issues)],
        ["검증 불가", number(counts.unverifiable)],
        ["AI 분석", result.model ? "포함" : "제외"],
        ["안내", "검증 결과는 회계감사 의견이나 투자 권유가 아닙니다."],
      ],
    },
    {
      name: "지적사항",
      widths: [16, 18, 28, 22, 18, 20, 18, 20, 20, 8, 28, 24, 44, 70],
      rows: [
        ["판정", "분류", "계정과목", "재무제표", "비교 자료 1", "금액 1", "비교 자료 2", "금액 2", "차이", "단위", "원인", "규칙", "근거", "판정 이유"],
        ...result.issues.map((issue): Cell[] => {
          const view = describeIssue(issue);
          const shown = shownPeriod(issue);
          const cause = causeOf(issue);
          return [
            issue.verdict,
            GROUP_NAME[issue.group],
            view.name,
            view.where,
            view.sides[0],
            amount(view.expression ? null : shown.reported),
            view.sides[1],
            amount(view.expression ? null : shown.computed),
            amount(view.expression ? null : shown.difference && withoutSign(shown.difference)),
            { ratio: "%", days: "", sum: "원", pair: "원" }[issue.kind],
            cause.name ? cause.name + (cause.estimated ? " (AI 추정)" : "") : "원인 미확인",
            ruleText(issue.rule).name,
            source(issue.rule),
            [view.reason, view.expression].filter(Boolean).join(". "),
          ];
        }),
      ],
    },
    ...(result.matched?.length
      ? [
          {
            name: "AI 매칭",
            widths: [28, 28, 22, 24, 50],
            rows: [
              ["계정과목", "AI가 이은 이름", "재무제표", "규칙", "안내"],
              ...result.matched.map((row): Cell[] => [row.account, row.target, [row.scope, row.statement].filter(Boolean).join(" "), ruleText(row.rule).name, `일치. ${MATCHED_NOTE}`]),
            ],
          },
        ]
      : []),
    ...(details
      ? [consistentSheet(details.items.filter((item) => item.verdict === "일치")), unverifiableSheet(details.items.filter((item) => item.verdict === "검증 불가"))]
      : [
          {
            name: "검증 불가",
            widths: [24, 50, 8, 80],
            rows: [
              ["규칙", "사유", "건수", "항목"],
              ...result.unverifiable.map((row): Cell[] => [ruleText(row.rule).name, row.reason, number(row.count), row.items.join(", ")]),
            ],
          },
        ]),
  ];
}

const value = (amount: string | undefined): Cell => (amount === undefined ? "" : { number: amount });

function consistentSheet(items: DetailItem[]): Sheet {
  return {
    name: "일치",
    widths: [24, 32, 46, 14, 20, 24, 14, 20, 30, 12, 24],
    rows: [
      ["규칙", "계정과목", "재무제표", "비교 자료 1", "금액 1", "위치 1", "비교 자료 2", "금액 2", "위치 2", "차이", "AI가 이은 이름"],
      ...items.map((item): Cell[] => {
        const [first, ...rest] = item.lines ?? [];
        const [side, other] = ruleText(item.rule).sides;
        const more = item.kind === "pair" ? 0 : rest.length - 1;
        return [
          ruleText(item.rule).name,
          item.account,
          itemPlace(item),
          side,
          item.kind === "days" ? "" : value(item.reported),
          first ? placeOf(first) : "",
          item.noteTable ? "주석" : other,
          item.kind === "days" ? "" : value(item.computed),
          rest[0] ? placeOf(rest[0]) + (more > 0 ? ` 외 ${more}곳` : "") : "",
          item.kind === "days" ? "" : value(item.difference && withoutSign(item.difference)),
          item.link ?? "",
        ];
      }),
    ],
  };
}

function unverifiableSheet(items: DetailItem[]): Sheet {
  return {
    name: "검증 불가",
    widths: [24, 50, 32, 46, 24, 20, 24, 40],
    rows: [
      ["규칙", "사유", "계정과목", "재무제표", "금액의 기간", "재무제표 금액", "위치", "공시에 없는 항목"],
      ...items.map((item): Cell[] => {
        const latest = item.amounts?.[0];
        return [
          ruleText(item.rule).name,
          item.reason,
          item.account,
          itemPlace(item),
          periodText(latest?.period ?? null),
          value(latest?.value),
          latest ? placeOf(latest) : "",
          (item.missing ?? []).join(", "),
        ];
      }),
    ],
  };
}
