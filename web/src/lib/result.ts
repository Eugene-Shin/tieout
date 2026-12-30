/** 검증 결과 JSON. worker/service/result.py가 만든다. 금액은 원 단위의 글자다. */

export type Verdict = "일치" | "오류" | "불일치 가능성" | "검토 필요" | "검증 불가";
export type Group = "금액 의심" | "XBRL 입력 문제" | "확인 필요";
export type Cause =
  | "금액"
  | "단위"
  | "연결·별도"
  | "부호"
  | "계산식"
  | "이름·열"
  | "XBRL 값"
  | "범위·표시 차이"
  | "기간";
export type Column = "sum" | "cross" | "audited" | "note" | "xbrl";

export interface Line {
  label: string;
  weight: string;
  value: string;
  file: string;
  line: number;
}

export interface Coverage {
  note: string;
  lines: Line[];
}

export interface Comparison {
  rule: string;
  period: string | null;
  verdict: Verdict;
  reason: string;
  reported: string | null;
  computed: string | null;
  difference: string | null;
  tolerance: string | null;
  expression: string | null;
  /** 상세 태깅된 주석의 세부 금액을 더해 비교했으면 그 표의 이름. */
  noteTable: string | null;
  /** 첫 줄은 공시된 금액, 나머지는 그것과 견준 금액이다. */
  lines: Line[];
  missing: string[];
}

export interface Issue {
  id: number;
  verdict: Verdict;
  group: Group;
  /** 코드가 정한 원인. */
  cause: Cause;
  account: string;
  statement: string;
  scope: string | null;
  rule: string;
  kind: "sum" | "pair" | "ratio" | "days";
  periods: Comparison[];
  /** 코드가 찾은 줄 묶음. */
  coverage: Coverage | null;
  /** AI의 답. 코드의 확인을 통과한 것만 state가 "가능한 원인"이다. */
  explanation: {
    state: "가능한 원인" | "확인 못 함" | "모델 응답 없음";
    reason: string;
    cause: string | null;
    label: string;
    note: string;
    text: string;
    coverage: Coverage | null;
  } | null;
  /** AI가 이름이 다른 두 줄을 같은 계정으로 이은 것. */
  link: { target: string; text: string } | null;
}

export interface MatrixRow {
  account: string;
  amount: string | null;
  /** others는 이 칸에서 맞지 않았거나 검증하지 못한 까닭이 더 있을 때 그 수다. */
  cells: Partial<Record<Column, { verdict: Verdict; issue: number | null; linked?: boolean; others?: number }>>;
}

export interface Matched {
  rule: string;
  account: string;
  statement: string;
  scope: string | null;
  target: string;
}

/** 일치했거나 검증하지 못한 비교 하나. 비어 있는 값은 적혀 있지 않다. */
export interface DetailItem {
  rule: string;
  kind: Issue["kind"];
  verdict: "일치" | "검증 불가";
  account: string;
  statement: string;
  scope?: string;
  period?: string;
  reason: string;
  reported?: string;
  computed?: string;
  difference?: string;
  tolerance?: string;
  /** 날짜를 계산한 규칙에만 있다. */
  expression?: string;
  noteTable?: string;
  lines?: Line[];
  /** 검증하지 못한 항목이 재무제표에 적힌 금액. 가장 최근 기간이 앞이다. */
  amounts?: { period: string; value: string; file: string; line: number }[];
  /** 공시에 없어 비교하지 못한 항목. */
  missing?: string[];
  /** AI가 같은 계정으로 이은 이름. */
  link?: string;
}

export interface Details {
  /** 결과의 detailsKey와 같아야 그 결과의 목록이다. */
  key: string;
  items: DetailItem[];
  /** 대조표의 줄마다 칸에 모인 지적의 번호와 items의 자리. */
  cells: Partial<Record<Column, { issues: number[]; items: number[] }>>[];
}

export interface Result {
  schema: 1;
  report: string;
  period: string | null;
  taxonomy: string | null;
  bodyProblem: string;
  /** 아직 확인하지 않은 새 사업연도의 공시이면 그 연도. */
  newYear: number | null;
  /** AI 분석에 쓴 모델. 하지 않았으면 null. */
  model: string | null;
  /** 질문의 상한을 넘어 AI에 묻지 않은 항목의 수. 전에 저장한 결과에는 없다. */
  modelUnasked?: number;
  /** AI 분석이 주석에서 짝을 찾지 못한 항목도 묻는지. 전에 저장한 결과에는 없고, 그때는 물었다. */
  asksNotes?: boolean;
  /** AI가 이름이 다른 두 줄을 이어 금액이 일치한 것. 전에 저장한 결과에는 없다. */
  matched?: Matched[];
  rules: { id: string; version: number }[];
  counts: { consistent: number; issues: number; errors: number; unverifiable: number };
  issues: Issue[];
  matrix: { scope: string; period: string; rows: MatrixRow[] } | null;
  consistent: { rule: string; count: number }[];
  unverifiable: { rule: string; reason: string; count: number; items: string[] }[];
  /** 이 결과의 목록을 가리는 표시. 목록이 없는, 전에 저장한 결과에는 없다. */
  detailsKey?: string;
  /** 저장하지 않는 결과에만 함께 온다. 저장한 결과는 볼 때 따로 읽는다. */
  details?: Details;
}
