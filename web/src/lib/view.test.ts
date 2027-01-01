import { describe, expect, it } from "vitest";
import sample from "@/lib/sample.json";
import { plainText, present } from "./present";
import type { Comparison, Issue, Line, Result } from "./result";
import { barTicks, causeOf, cellAmount, describeIssue, documentName, groupIssues, modelProgress, periodText, summary, unmatchedOf, unusedRules } from "./view";

const result = present(sample as Result);
const issue = (id: number): Issue => result.issues[id - 1]!;

describe("기간", () => {
  const year = { report: "사업보고서", period: "2025-01-01~2025-12-31" };
  const march = { report: "사업보고서", period: "2024-04-01~2025-03-31" };
  const february = { report: "사업보고서", period: "2024-03-01~2025-02-28" };
  const half = { report: "반기보고서", period: "2025-01-01~2025-06-30" };
  it.each([
    ["2025-01-01~2025-12-31", year, "당기(2025년)"],
    ["2024-01-01~2024-12-31", year, "전기(2024년)"],
    ["2025-12-31", year, "당기말(2025.12.31)"],
    ["2023-12-31", year, "전전기말(2023.12.31)"],
    ["2022-12-31", year, "2022.12.31"],
    ["2025-10-01~2025-12-31", year, "2025.10.1~2025.12.31"],
    ["2023-04-01~2024-03-31", march, "전기(2023.4.1~2024.3.31)"],
    ["2024-02-29", february, "전기말(2024.2.29)"],
    ["2025-06-30", half, "당반기말(2025.6.30)"],
    ["2024-12-31", half, "전기말(2024.12.31)"],
    ["2024-01-01~2024-06-30", half, "전반기(2024.1.1~2024.6.30)"],
    ["2025-04-01~2025-06-30", half, "2025.4.1~2025.6.30"],
    ["2025-12-31", undefined, "2025.12.31"],
    [null, year, ""],
  ])("%s", (period, fiscal, text) => expect(periodText(period, fiscal)).toBe(text));
});

describe("쓰는 말", () => {
  it("보고서 종류를 모르는 공시도 연다", () => {
    expect(present({ ...(sample as Result), report: null }).issues).toHaveLength(sample.issues.length);
  });

  const fiscal = { report: "사업보고서", period: "2025-01-01~2025-12-31" };
  it.each([
    ["두 금액의 차이가 허용 오차를 넘음", "두 금액의 차이가 단수차이 허용 범위를 넘음"],
    ["모델이 이은 항목. 본문 금액과 다름", "AI가 연결한 항목. 재무제표 본문 금액과 다름"],
    ["공시 본문에서도 두 금액이 다름", "사업보고서에서도 두 금액이 다름"],
    ["공시 본문이 없어 주석을 읽지 않음", "사업보고서가 없어 주석을 읽지 않음"],
    ["본문 재무제표의 단위가 감사보고서와 달라 비교하지 않음", "사업보고서 재무제표의 단위가 감사보고서와 달라 비교하지 않음"],
    ["재무상태표에 2023-12-31 값이 없음", "재무상태표에 전전기말(2023.12.31) 값이 없음"],
    ["ifrs-full_EquityAttributableToOwnersOfParent: 정밀도가 없음", "지배기업 소유주지분: 정밀도가 없음"],
    ["entity00127255_udf_BS_2025: 정밀도가 없음", "한글 이름이 없는 항목: 정밀도가 없음"],
    ["보고서와 감사보고서의 손익계산서 - 별도", "사업보고서와 감사보고서의 손익계산서 - 별도"],
    ["[D210000] 재무상태표", "재무상태표"],
  ])("%s", (text, plain) => expect(plainText(text, fiscal)).toBe(plain));

  it("반기보고서는 사업보고서라고 적지 않는다", () => {
    expect(plainText("공시 본문과 대조하지 않음", { report: "반기보고서", period: null })).toBe("반기보고서와 대조하지 않음");
  });
});

describe("결과 요약", () => {
  it("비교한 수와 판정별 수를 센다", () => {
    expect(summary(result)).toEqual({ compared: 214, consistent: 171, errors: 2, others: 5, unverifiable: 36 });
  });

  it("막대는 지적을 하나씩, 검증 불가는 끝에 한 덩어리로 보인다", () => {
    const ticks = barTicks(result);
    expect(ticks.filter((t) => t.kind === "error")).toHaveLength(2);
    expect(ticks.filter((t) => t.kind === "other")).toHaveLength(5);
    expect(ticks.at(-1)).toEqual({ kind: "unverifiable", size: 36 });
  });

  it("비교가 많으면 줄이되 지적은 빠뜨리지 않는다", () => {
    const many = { ...result, counts: { consistent: 20000, issues: 7, errors: 2, unverifiable: 3 } };
    const ticks = barTicks(many);
    expect(ticks.length).toBeLessThan(230);
    expect(ticks.filter((t) => t.kind === "error" || t.kind === "other")).toHaveLength(7);
    expect(ticks.at(-1)).toEqual({ kind: "unverifiable", size: 2 });
  });

  it("쓰이지 않은 규칙은 이름으로 모은다", () => {
    expect(unusedRules(result)).toContain("정보보호 투자액 비율");
    expect(unusedRules(result)).not.toContain("주석 금액 대사");
  });

  it("지적을 분류별로 묶는다", () => {
    expect(groupIssues(result.issues).map((g) => [g.name, g.issues.length])).toEqual([
      ["금액 불일치", 3],
      ["XBRL 태깅", 2],
      ["차이 사유 확인", 2],
    ]);
  });
});

describe("지적 하나", () => {
  it("주석의 세부 금액은 더한 줄을 모두 보이고 다른 표의 금액과 섞지 않는다", () => {
    const table = "주석 [D834335a] 기타손실";
    const line = (label: string, value: string): Line => ({ label, weight: "1", value, file: "r.xbrl", line: 1 });
    const compared = (period: string, verdict: Comparison["verdict"], noteTable: string, donation: string): Comparison => ({
      ...issue(1).periods[0]!,
      period,
      periodName: periodText(period, { report: "", period: null }),
      verdict,
      noteTable,
      reported: "900",
      computed: "950",
      difference: "-50",
      lines: [line("기타손실", "900"), line("기부금", donation), line("잡손실", "650")],
    });
    const breakdown: Issue = {
      ...issue(1),
      kind: "sum",
      rule: "note-amount",
      cause: "금액",
      account: "기타손실",
      scope: "별도",
      periods: [
        compared("2024-01-01~2024-12-31", "불일치 가능성", table, "300"),
        { ...compared("2025-01-01~2025-12-31", "일치", table, "301"), lines: [line("기타손실", "900"), line("전체", "900")] },
        compared("2025-01-01~2025-12-31", "일치", table, "301"),
        compared("2025-01-01~2025-12-31", "일치", "주석 [D871100] 비용", "302"),
      ],
      coverage: null,
      explanation: null,
      link: null,
    };
    const view = describeIssue(breakdown);
    expect(view.where).toBe("별도, 2024년, 주석: 기타손실");
    expect(view.steps.map((s) => [s.label, s.value, s.sign])).toEqual([
      ["기부금", "300", ""],
      ["잡손실", "650", "+"],
      ["주석 세부 합계", "950", "="],
      ["재무제표", "900", ""],
    ]);
    expect(view.documents[0]!.columns).toEqual(["2024년", "2025년"]);
    expect(view.documents[0]!.rows.map((r) => [r.label, r.values, r.marked])).toContainEqual(["기부금", ["300", "301"], false]);
    expect(view.log).toContainEqual(["다른 기간", "2025년 주석: 기타손실 일치 2건, 2025년 주석: 비용 일치"]);
    expect(view.matching.text).not.toContain("같은 계정명");
    const repeated = { ...breakdown.periods[0]!, lines: [line("기타손실", "900"), line("공시금액", "950")] };
    expect(describeIssue({ ...breakdown, periods: [repeated] }).steps.map((s) => s.label)).toEqual(["재무제표", "주석 공시금액"]);
  });

  it("인증 기간은 금액 대신 계산식을 보인다", () => {
    const shown = {
      ...issue(1).periods[0]!,
      period: null,
      reason: "유효기간이 3년이 아님",
      reported: "1105",
      computed: "1096",
      difference: "9",
      expression: "2023-01-05 + 3년 = 2026-01-05, 적힌 만료일 2026-01-14, 차이 9일",
      lines: [{ label: "ISMS 2023.1.5 ~ 2026.1.14", weight: "1", value: "1105", file: "a.xlsx", line: 7 }],
    };
    const certificate: Issue = {
      ...issue(1),
      kind: "days",
      rule: "kisa-certificate-length",
      cause: "기간",
      group: "확인 필요",
      account: "ISMS",
      statement: "2026년 정보보호 공시 인증",
      periods: [shown],
      coverage: null,
      explanation: null,
    };
    const view = describeIssue(certificate);
    expect(view).toMatchObject({ name: "ISMS", where: "2026년 정보보호 공시 인증, 7행", steps: [], expression: shown.expression, difference: "" });
    expect(view.log).toContainEqual(["날짜 계산", shown.expression]);
    expect(describeIssue({ ...certificate, account: "" }).name).toBe("정보보호 인증 유효기간");
    expect(view.documents[0]!.rows).toEqual([{ label: "ISMS 2023.1.5 ~ 2026.1.14", values: [], marked: true }]);
  });

  it("공시 전 파일의 서류도 이름으로 구분한다", () => {
    const files = ["contents.xml", "감사보고서 contents.xml", "연결감사보고서 contents.xml", "20260310000001_00761.xml"];
    expect(files.map((file) => documentName(file))).toEqual(["사업보고서", "감사보고서", "연결감사보고서", "연결감사보고서"]);
  });

  it("공시된 금액과 견준 금액을 같은 단위로 적는다", () => {
    const view = describeIssue(issue(1));
    expect(view).toMatchObject({
      sides: ["자본변동표", "재무상태표"],
      reported: "78,935",
      computed: "79,835",
      difference: "900",
      tolerance: "1,000,000원",
      unit: "백만원",
      why: "두 금액의 차이가 단수차이 허용 범위를 넘음",
      where: "연결, 당기말(2025.12.31)",
    });
    expect(view.documents.map((d) => d.name)).toEqual(["XBRL", "사업보고서"]);
    expect(view.documents[0]!.columns).toEqual(["당기말(2025.12.31)", "전기말(2024.12.31)"]);
    expect(view.documents[0]!.rows[0]).toMatchObject({ label: "자본변동표 이익잉여금", values: ["78,935", "70,510"], marked: true });
  });

  it("읽은 줄이 많으면 줄이고, 서류마다 같은 기간을 같은 자리에 놓는다", () => {
    const [xbrl, body] = describeIssue(issue(1)).documents;
    expect(body!.columns).toEqual(xbrl!.columns);
    expect(body!.rows[0]!.values.at(-1)).toBe("");
    expect(xbrl!.lines).toBe("412, 1311행");
    expect(describeIssue(issue(2)).documents[0]!.lines).toBe("871, 879, 887, 895행 외 1곳");
  });

  it("합계는 세부 계정을 부호와 함께 늘어놓는다", () => {
    const view = describeIssue(issue(4));
    expect(view.steps.map((s) => [s.label, s.value, s.sign])).toEqual([
      ["영업에서 창출된 현금", "14,620", ""],
      ["이자수취", "310", "+"],
      ["이자지급", "1,240", "−"],
      ["법인세납부", "(2,680)", "−"],
      ["세부 계정 합계", "16,370", "="],
      ["공시 금액", "11,010", ""],
    ]);
  });

  it("주석과 비교하면 주석 번호를 적는다", () => {
    const [first] = issue(3).periods as [Comparison];
    const [ours, theirs] = first.lines as [Line, Line];
    const lines = [ours, { ...theirs, label: "주석 12 무형자산 / 당기말" }];
    const note = { ...issue(3), rule: "note-amount", periods: [{ ...first, lines }] };
    expect(describeIssue(note).sides).toEqual(["재무제표", "주석 12"]);
  });

  it("같은 기간에 견준 다른 주석은 열이 아니라 줄로 나눈다", () => {
    const [first] = issue(3).periods as [Comparison];
    const [ours, theirs] = first.lines as [Line, Line];
    const compared = (period: string, verdict: Comparison["verdict"], label: string, value: string): Comparison => ({
      ...first, period, periodName: period, verdict, computed: value, lines: [ours, { ...theirs, label, value }],
    });
    const note: Issue = {
      ...issue(3),
      rule: "note-amount",
      link: null,
      periods: [
        compared("2025-12-31", "검토 필요", "주석 32 기타채권 > 당기말", "1536000000"),
        compared("2025-12-31", "일치", "주석 6 소계 > 당기말", "2636000000"),
        compared("2025-12-31", "일치", "주석 9 소계 > 당기말", "2636000000"),
        compared("2024-12-31", "일치", "주석 6 소계 > 전기말", "2339000000"),
      ],
    };
    const view = describeIssue(note);
    const table = view.documents.find((d) => d.rows.some((row) => row.label.startsWith("주석")))!;
    expect(table.columns).toEqual(["2025-12-31", "2024-12-31"]);
    expect(table.rows.filter((row) => row.label.startsWith("주석"))).toEqual([
      { label: "주석 32 기타채권", values: ["1,536", ""], marked: true },
      { label: "주석 6 소계", values: ["2,636", "2,339"], marked: false },
      { label: "주석 9 소계", values: ["2,636", ""], marked: false },
    ]);
    expect(view.log).toContainEqual(["같은 기간", "주석 32와는 차이, 주석 6과는 일치, 주석 9와는 일치"]);
    expect(view.log).toContainEqual(["다른 기간", "2024-12-31 주석 6 일치"]);
  });

  it("재무제표와 주석의 부호가 다르면 크기만 견준 것을 알린다", () => {
    const [first] = issue(3).periods as [Comparison];
    const opposite = { ...first, reported: "-376000000", computed: "376000000", difference: "0", lines: [] };
    const log = describeIssue({ ...issue(3), rule: "note-amount", periods: [opposite] }).log;
    expect(log).toContainEqual(["금액 비교(부호 제외)", "376 − 376 = 0"]);
  });

  it("가장 최근의 어긋난 기간을 보인다", () => {
    const [now, before] = issue(4).periods as [Comparison, Comparison];
    const view = describeIssue({ ...issue(4), periods: [before, now] });
    expect(view.where).toBe("연결, 당기(2025년)");
  });

  it("AI가 합칠 계정을 고르면 그 줄들을 보인다", () => {
    const view = describeIssue(issue(7));
    expect(view.matching.mark).toBe("AI 선택");
    expect(view.steps.map((s) => s.label)).toEqual(["사업보고서", "감사보고서"]);
    const audit = view.documents.find((d) => d.name === "연결감사보고서")!;
    expect(audit.rows.map((r) => r.label)).toEqual(["기타유동자산", "선급금", "선급비용"]);
  });

  it("AI가 이은 계정은 AI 매칭으로 적는다", () => {
    expect(describeIssue(issue(3)).matching).toMatchObject({
      text: "무형자산, 영업권 및 기타의 무형자산",
      mark: "AI 매칭",
    });
    expect(describeIssue(issue(1)).matching.mark).toBeNull();
  });
});

describe("원인", () => {
  it("코드가 정한 원인에는 표시를 붙이지 않는다", () => {
    expect(causeOf(issue(4))).toMatchObject({ name: "부호 반대", estimated: false });
  });

  it("AI가 낸 원인에는 추정이라고 적는다", () => {
    expect(causeOf(issue(2))).toMatchObject({ name: "전기 금액 기재", estimated: true });
  });

  it("코드의 확인을 통과하지 못한 AI의 답은 원인으로 보이지 않는다", () => {
    const explanation = {
      ...issue(2).explanation!,
      state: "확인 못 함" as const,
      reason: "모델이 목록의 원인으로 설명하지 못함",
      cause: "목록에 없음",
    };
    expect(causeOf({ ...issue(2), explanation })).toMatchObject({ name: null, estimated: false });
  });

  it("합계의 원인을 묻지 않았으면 미확인으로 둔다", () => {
    expect(causeOf({ ...issue(2), explanation: null }).name).toBeNull();
  });
});

describe("대조표 칸의 금액", () => {
  const found = (reported: string, computed: string, difference: string | null) =>
    ({ periods: [{ verdict: "검토 필요", period: "2025-12-31", reported, computed, difference }] }) as Issue;
  it.each([
    ["반올림하면 같아 보이면 차이를 원으로", "2217976190", "2217946000", "30190", "30,190원", true],
    ["차이가 음수여도 크기만", "2217946000", "2217976190", "-30190", "30,190원", true],
    ["음수끼리도", "-2217976190", "-2217946000", "-30190", "30,190원", true],
    ["달라 보이면 다른 쪽 금액", "2636124532", "1536125000", "1099999532", "1,536", false],
    ["반올림 경계에서 갈리면 금액", "2500500000", "2500499999", "1", "2,500", false],
    ["백만원이 안 되는 금액", "300000", "290000", "10000", "290,000원", false],
  ])("%s", (_, reported, computed, difference, text, isDifference) => {
    const shown = cellAmount(found(reported, computed, difference), reported);
    expect(shown).toEqual({ text, isDifference });
  });

  it("앞 열의 금액이 견준 금액에 없으면 차이를 적지 않는다", () => {
    expect(cellAmount(found("2217976190", "2217946000", "30190"), "2218000000")).toEqual({ text: "2,218", isDifference: false });
  });

  it("견준 금액이 없으면 적지 않는다", () => {
    expect(cellAmount({ periods: [{ verdict: "검토 필요", period: null, reported: "1", computed: null, difference: null }] } as Issue, "1")).toBeNull();
  });
});

describe("unmatchedOf", () => {
  const row = (reason: string, count: number) => ({ rule: "r", reason, count, items: ["가", "나", "다", "라"].slice(0, count) });
  it("감사보고서에서 찾지 못한 것을 먼저 알리고 이름은 세 개만 적는다", () => {
    const unverifiable = [row("같은 금액이 실린 주석 표를 찾지 못함", 2), row("감사보고서에서 같은 항목을 찾지 못함", 30)];
    expect(unmatchedOf({ ...result, unverifiable })).toEqual({ place: "감사보고서", names: ["가", "나", "다"], count: 30 });
    expect(unmatchedOf({ ...result, unverifiable: unverifiable.slice(0, 1) })).toEqual({ place: "주석", names: ["가", "나"], count: 2 });
  });
  it("주석을 AI에 묻지 않는 서버에서는 주석을 알리지 않는다", () => {
    expect(unmatchedOf({ ...result, asksNotes: false, unverifiable: [row("같은 금액이 실린 주석 표를 찾지 못함", 2)] })).toBeNull();
  });
  it("AI가 찾아볼 것이 없으면 알리지 않는다", () => {
    expect(unmatchedOf({ ...result, unverifiable: [row("전기 금액 없음", 1)] })).toBeNull();
  });
});

describe("modelProgress", () => {
  const item = { stage: "MODEL", state: "RUNNING", modelQuestions: null, modelAsked: null, ahead: null, secondsLeft: null } as const;
  it("물을 수를 알기 전에는 분석 중이라고만 한다", () => {
    expect(modelProgress(item)).toBe("AI 분석 중. AI 서버가 붐비면 한 시간 넘게 걸릴 수 있으며, 화면을 닫아도 계속됩니다.");
  });
  it("남은 질문과 시간을 보인다", () => {
    expect(modelProgress({ ...item, modelQuestions: 40, modelAsked: 10, secondsLeft: 181 })).toContain("질문 40개 중 10개 완료, 약 4분 남음.");
  });
  it("기다릴 때는 앞에 있는 수와 시작까지 남은 시간을 보인다", () => {
    expect(modelProgress({ ...item, state: "QUEUED", ahead: 2, secondsLeft: 210 })).toContain("앞에 2건이 있으며 약 4분 뒤에 시작");
  });
});
