import type { Verdict } from "./result";

/** GET /api/rules의 한 줄. worker/service/catalog.py가 만든다. */
export interface CatalogRule {
  id: string;
  tier: "A" | "B" | "C" | "D";
  highest: Verdict;
  source: { document: string; clause: string; url: string };
  validFrom: string;
  validTo: string | null;
  reports: string[];
}

interface RuleText {
  name: string;
  /** 비교하는 두 금액. */
  pair: string;
  /** 공시된 금액과 그것과 견준 금액이 실린 곳. */
  sides: [string, string];
  /** 두 금액을 같은 계정으로 이은 방법. */
  matching: string;
  caution: string;
}

const RESTATED = "회계정책을 소급 적용하거나 재무제표를 재작성하면 다를 수 있습니다.";
const RATIO_CAUTION =
  '반올림 방식이 정해져 있지 않아 0.1%p 차이는 일치로 봅니다. 2018년까지는 당시 가이드라인을 확인하지 못해 "검토 필요"로 판정합니다.';

const NEW_STANDARD_CAUTION =
  '새 회계기준을 따른 공시로 아직 확인하지 않아 "불일치 가능성"으로 판정합니다.';

const TEXTS: Record<string, RuleText> = {
  "xbrl-calculation-linkbase": {
    name: "XBRL 계산식 합계",
    pair: "공시된 합계 = 계산 링크베이스에 정의된 세부 계정의 합",
    sides: ["공시 금액", "세부 계정 합계"],
    matching: "XBRL 계산식에 포함된 계정",
    caution:
      '부호를 바꾸면 합계가 맞거나, 세부 계정이 빠졌거나, 비교한 모든 기간의 합계가 맞지 않으면 "불일치 가능성"으로 판정합니다. 반기·분기보고서는 "불일치 가능성"으로 판정합니다.',
  },
  "equity-component-balance": {
    name: "자본 항목 기말잔액",
    pair: "자본변동표 기말잔액 = 재무상태표의 같은 계정",
    sides: ["자본변동표", "재무상태표"],
    matching: "같은 표준계정 사용",
    caution: '재무제표 본문에서도 두 금액이 다를 때만 "오류"로 판정합니다. 반기·분기보고서는 "불일치 가능성"으로 판정합니다.',
  },
  "audited-statement-amount": {
    name: "감사보고서 금액 대사",
    pair: "사업보고서 재무제표 = 첨부 감사보고서",
    sides: ["사업보고서", "감사보고서"],
    matching: "같은 계정명 사용",
    caution: '잘못된 지적의 원인을 고쳐 다시 검사할 때까지 "불일치 가능성"으로 판정합니다.',
  },
  "closing-cash-balance": {
    name: "기말 현금및현금성자산",
    pair: "현금흐름표 기말 현금 = 재무상태표 현금및현금성자산",
    sides: ["현금흐름표", "재무상태표"],
    matching: "같은 표준계정 사용",
    caution:
      "당좌차월이나 매각예정으로 분류한 현금이 있으면 두 금액이 다를 수 있습니다. 주석의 조정 내역을 확인해 주세요.",
  },
  "note-amount": {
    name: "주석 금액 대사",
    pair: "재무제표 금액 = 주석의 같은 계정 금액 또는 세부 금액의 합",
    sides: ["재무제표", "주석"],
    matching: "같은 계정명 사용",
    caution:
      "주석 표는 형식이 정해져 있지 않아 포함한 범위가 다를 수 있습니다. 주석까지 XBRL로 낸 회사는 회사가 XBRL에 적은 구분대로 세부 금액을 더해 비교합니다.",
  },
  "xbrl-source-amount": {
    name: "XBRL 금액 대사",
    pair: "XBRL 금액 = 재무제표 본문 금액",
    sides: ["XBRL", "재무제표 본문"],
    matching: "같은 계정명 사용",
    caution:
      "두 금액이 같아야 한다고 정한 조항은 찾지 못했습니다. 이 비교만으로는 어느 쪽이 틀렸는지 알 수 없습니다.",
  },
  "statement-scope": {
    name: "연결·별도 금액 혼입",
    pair: "연결재무제표에는 연결 금액, 별도재무제표에는 별도 금액",
    sides: ["사업보고서", "감사보고서"],
    matching: "같은 계정명 사용",
    caution:
      "연결과 별도의 금액이 서로 다른 계정만 비교하고, 그 대부분이 반대쪽 금액일 때 지적합니다.",
  },
  "statement-unit": {
    name: "재무제표 표시 단위",
    pair: "재무제표 표시 단위 = 감사보고서 금액으로 확인한 단위",
    sides: ["사업보고서", "감사보고서"],
    matching: "같은 계정명 사용",
    caution: "한 기간의 금액 대부분이 1,000배나 100만 배 다를 때만 지적합니다.",
  },
  "note-unit": {
    name: "주석 표시 단위",
    pair: "주석 표시 단위 = 재무제표 금액으로 확인한 단위",
    sides: ["주석", "재무제표"],
    matching: "같은 계정명 사용",
    caution: "주석과 재무제표의 숫자가 같은데 단위를 다르게 읽어야만 맞을 때 지적합니다.",
  },
  "summary-unit": {
    name: "요약재무정보 표시 단위",
    pair: "요약재무정보 표시 단위 = 재무제표 금액으로 확인한 단위",
    sides: ["요약재무정보", "재무제표"],
    matching: "같은 계정명 사용",
    caution: "요약재무정보와 재무제표의 숫자가 같은데 단위를 다르게 읽어야만 맞을 때 지적합니다.",
  },
  "operating-profit-reconciliation": {
    name: "영업손익 조정표 합계",
    pair: "제1118호의 영업손익 + 조정 항목 = 종전 기준 영업손익",
    sides: ["조정표 금액", "다시 더한 금액"],
    matching: "조정표의 줄 이름이나 XBRL 구성요소",
    caution: `조정표의 양식이 정해져 있지 않아 표를 확실히 읽지 못하면 "검증 불가"로 표시합니다. ${NEW_STANDARD_CAUTION}`,
  },
  "operating-profit-statement": {
    name: "영업손익 조정표 대사",
    pair: "손익계산서 영업손익 = 조정표의 제1118호 영업손익",
    sides: ["손익계산서", "조정표"],
    matching: "조정표의 줄 이름이나 XBRL 구성요소",
    caution: NEW_STANDARD_CAUTION,
  },
  "line-item-reconciliation": {
    name: "손익 항목별 조정표",
    pair: "종전 금액 + 조정 = 제1118호 금액",
    sides: ["제1118호 금액", "다시 더한 금액"],
    matching: "조정표의 같은 줄",
    caution: `제1118호를 처음 적용한 회계연도의 공시에만 씁니다. ${NEW_STANDARD_CAUTION}`,
  },
  "kisa-investment-ratio": {
    name: "정보보호 투자액 비율",
    pair: "정보보호 투자액 ÷ 정보기술 투자액",
    sides: ["공시된 비율", "다시 계산한 비율"],
    matching: "",
    caution: RATIO_CAUTION,
  },
  "kisa-staff-ratio": {
    name: "정보보호 인력 비율",
    pair: "정보보호 전담인력 ÷ 정보기술 인력",
    sides: ["공시된 비율", "다시 계산한 비율"],
    matching: "",
    caution: RATIO_CAUTION,
  },
  "kisa-certificate-length": {
    name: "정보보호 인증 유효기간",
    pair: "ISMS·ISMS-P 인증의 만료일 = 시작일 + 3년",
    sides: ["", ""],
    matching: "",
    caution: "법에 만료일을 적는 방법이 없어 3일까지는 일치로 봅니다. 재발급한 인증서의 기간은 확인하지 못해 다를 수 있습니다.",
  },
  "kisa-certificate-year": {
    name: "인증의 공시대상연도 유효 여부",
    pair: "인증 유효기간이 공시대상연도와 하루 이상 겹침",
    sides: ["", ""],
    matching: "",
    caution: "공시대상연도가 끝난 뒤에 시작된 인증이나 그 전에 만료된 인증을 적었을 때 지적합니다.",
  },
  "opening-cash-balance": {
    name: "기초 현금및현금성자산",
    pair: "당기 기초 = 전기 기말",
    sides: ["당기 기초", "전기 기말"],
    matching: "같은 표준계정 사용",
    caution: `${RESTATED} 반기·분기보고서에는 비교할 전기 말 금액이 없어 "검증 불가"로 표시합니다.`,
  },
  "opening-equity-balance": {
    name: "기초 자본총계",
    pair: "당기 기초 = 전기 기말",
    sides: ["당기 기초", "전기 기말"],
    matching: "같은 표준계정 사용",
    caution: RESTATED,
  },
};

/** 같은 규칙을 기준이 바뀐 해마다 나눠 적은 것은 하나로 본다. 예: kisa-staff-ratio-2022 */
export function family(id: string): string {
  return Object.keys(TEXTS).find((known) => id === known || id.startsWith(`${known}-`)) ?? id;
}

/** 새 회계기준(K-IFRS 제1118호)을 따르는 공시에만 쓰는 규칙인지. 등급과 기간이 옛 규칙과 다르다. */
function isNewStandard(id: string): boolean {
  return id.endsWith("-1118");
}

export function ruleText(id: string): RuleText {
  const text = TEXTS[family(id)];
  if (!text) return { name: id, pair: "", sides: ["공시 금액", "비교 금액"], matching: "", caution: "" };
  if (!isNewStandard(id)) return text;
  const caution = id === "equity-component-balance-1118" ? NEW_STANDARD_CAUTION : text.caution;
  return { ...text, name: `${text.name} (제1118호)`, caution };
}

export interface RuleRow extends RuleText {
  id: string;
  tier: CatalogRule["tier"];
  highest: Verdict;
  document: string;
  clause: string;
  url: string;
  years: string;
  reports: string;
}

/** 화면에 한 줄로 보일 규칙. 여러 해로 나뉜 것은 지금 쓰는 것을 대표로 한다. */
export function ruleRows(catalog: CatalogRule[]): RuleRow[] {
  const row = (id: string) => (isNewStandard(id) ? id : family(id));
  const rows = [...new Set(catalog.map((rule) => row(rule.id)))].map((id) => {
    const inOrder = catalog.filter((rule) => row(rule.id) === id).sort((a, b) => a.validFrom.localeCompare(b.validFrom));
    const now = inOrder.at(-1)!;
    // 등급이 다른 해는 유의 사항에 적혀 있다.
    const from = inOrder.find((rule) => rule.tier === now.tier)!.validFrom.slice(0, 4);
    const until = now.validTo?.slice(0, 4);
    return {
      ...ruleText(id),
      id,
      tier: now.tier,
      highest: now.highest,
      ...now.source,
      years: until ? (until === from ? `${from}년` : `${from}년 ~ ${until}년`) : isNewStandard(id) ? `${from}년부터` : `${from}년 ~ 현재`,
      reports: now.reports.join(", "),
    };
  });
  return rows.toSorted((a, b) => a.tier.localeCompare(b.tier));
}
