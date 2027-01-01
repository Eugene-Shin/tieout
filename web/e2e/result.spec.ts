import { ANONYMOUS, expect, MEMBER, problem, CODE_RESULT, RESULT, test, UNMATCHED_RESULT, verification } from "./api";

const FILING = "/api/filings/20260318000001";
const JOB = "/api/verifications/11111111-1111-4111-8111-111111111111";
const PAGE = JOB.replace("/api/verifications", "/results");

test("예시 결과에서 지적을 열고 다음 지적으로 넘긴다", async ({ page }) => {
  await page.goto("/example");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("으라차차전자");
  await page.getByRole("link", { name: /불일치|오류|검토/ }).first().click();
  await expect(page).toHaveURL(/issue=1/);
  await page.getByRole("link", { name: "다음 지적사항" }).click();
  await expect(page).toHaveURL(/issue=2/);
  await page.goBack();
  await expect(page).toHaveURL(/\/example$/);
});

test("안내는 닫아도 화면에 새로 들어오면 다시 보인다", async ({ page, api }) => {
  api
    .on(`GET ${FILING}`, () => ({ ...verification(), company: "으라차차전자" }))
    .on(`GET ${FILING}/result`, () => UNMATCHED_RESULT);
  await page.goto("/filings/20260318000001");
  const ad = page.getByRole("complementary", { name: "AI 분석 안내" });
  await expect(ad).toContainText("감사보고서에서 찾지 못한 계정과목이 5개 있습니다!");
  await expect(ad).toContainText("무형자산, 대여금, 보증금 외 2개.");
  await expect(ad.getByRole("link", { name: "로그인하고 AI 분석 받기" })).toHaveAttribute("href", "/login?next=%2Ffilings%2F20260318000001");
  // 안내와 같은 일을 하는 버튼을 나란히 두지 않는다.
  await expect(page.getByRole("button", { name: "AI 분석하기" })).toHaveCount(0);
  await page.getByRole("button", { name: "안내 닫기" }).click();
  await expect(page.getByRole("button", { name: "AI 분석하기" })).toBeVisible();
  await expect(ad).toHaveCount(0);
  // 같은 화면 안에서 옮겨 다닐 때는 다시 뜨지 않는다.
  await page.getByRole("button", { name: /검증 불가/ }).click();
  await expect(page).toHaveURL(/tab=unverifiable/);
  await page.goBack();
  await page.getByRole("link", { name: /불일치|오류|검토/ }).first().click();
  await expect(page).toHaveURL(/issue=1/);
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("으라차차전자");
  await expect(ad).toHaveCount(0);
  await page.getByRole("link", { name: "새 검증" }).first().click();
  await expect(ad).toBeVisible();
});

test("검증이 진행되는 동안 단계를 보이고 끝나면 결과로 바뀐다", async ({ page, api }) => {
  let asked = 0;
  api.on(`GET ${JOB}`, () =>
    ++asked < 3 ? verification({ state: "RUNNING", step: "VERIFY", issues: null, errors: null, unverifiable: null }) : verification(),
  );
  api.on(`GET ${JOB}/result`, () => CODE_RESULT);
  await page.goto(PAGE);
  await expect(page.getByText("진행 중")).toBeVisible();
  await expect(page.getByRole("button", { name: /지적사항/ })).toBeVisible();
});

test("실패하면 이유를 보인다", async ({ page, api }) => {
  api.on(`GET ${JOB}`, () =>
    verification({ state: "FAILED", failure: "XBRL 파일이 없는 공시입니다.", issues: null, errors: null, unverifiable: null }),
  );
  await page.goto(PAGE);
  await expect(page.getByText("XBRL 파일이 없는 공시입니다.")).toBeVisible();
});

test("없는 결과는 없다고 알린다", async ({ page, api }) => {
  api.on(`GET ${JOB}`, () => problem(404, "검증 결과를 찾을 수 없습니다."));
  await page.goto(PAGE);
  await expect(page.getByText("검증 결과를 찾을 수 없습니다.")).toBeVisible();
});

test("로그인하지 않고 AI 분석을 누르면 안내하고, 로그인하고 돌아오면 이어서 요청한다", async ({ page, api }) => {
  api
    .on(`GET ${FILING}`, () => ({ ...verification(), title: "사업보고서" }))
    .on(`GET ${FILING}/result`, () => CODE_RESULT)
    .on("POST /api/verifications", () => ({ id: verification().id }))
    .on(`GET ${JOB}`, () => verification({ withModel: true }))
    .on(`GET ${JOB}/result`, () => CODE_RESULT);
  await page.goto("/filings/20260318000001");
  await page.getByRole("button", { name: "AI 분석하기" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("로그인이 필요합니다");
  await dialog.getByRole("button", { name: "로그인" }).click();
  await expect(page.getByRole("link", { name: /네이버/ })).toHaveAttribute("href", /\/oauth2\/authorization\/naver\?next=%2Ffilings%2F20260318000001/);

  api.session(MEMBER);
  await page.goto("/filings/20260318000001");
  await expect(page).toHaveURL(new RegExp(PAGE));
  expect(api.sent).toEqual([
    { method: "POST", path: "/api/verifications", body: { rceptNo: "20260318000001", withModel: true }, csrf: "csrf-token" },
  ]);
});

test("외부 모델을 쓰면 AI 분석을 누르기 전에 어디로 전송되는지 알린다", async ({ page, api }) => {
  api.session({ ...ANONYMOUS, modelProvider: "Google" });
  api
    .on(`GET ${FILING}`, () => ({ ...verification(), title: "사업보고서" }))
    .on(`GET ${FILING}/result`, () => CODE_RESULT);
  await page.goto("/filings/20260318000001");
  await expect(page.locator(".result-note").getByText(/외부\(Google\)로 전송/)).toBeVisible();
  await page.getByRole("button", { name: "AI 분석하기" }).click();
  await expect(page.getByRole("dialog").getByText(/외부\(Google\)로 전송/)).toBeVisible();
});

test("AI 추론 서버가 꺼져 있으면 AI 분석을 권하지 않는다", async ({ page, api }) => {
  api
    .session({ ...ANONYMOUS, modelReady: false })
    .on(`GET ${FILING}`, () => ({ ...verification(), title: "사업보고서" }))
    .on(`GET ${FILING}/result`, () => CODE_RESULT);
  await page.goto("/filings/20260318000001");
  await expect(page.getByRole("button", { name: "결과 내려받기" })).toBeVisible();
  await expect(page.getByRole("button", { name: "AI 분석하기" })).toHaveCount(0);
});

test("결과를 엑셀 파일로 내려받는다", async ({ page }) => {
  await page.goto("/example");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "결과 내려받기" }).click();
  expect((await download).suggestedFilename()).toMatch(/으라차차전자.*\.xlsx$/);
});

test("서버가 준 글은 HTML로 읽지 않는다", async ({ page, api }) => {
  const company = `<img src=x onerror="document.title='뚫림'">`;
  api.on(`GET ${FILING}`, () => ({ ...verification({ company }), title: "사업보고서" })).on(`GET ${FILING}/result`, () => CODE_RESULT);
  await page.goto("/filings/20260318000001");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("<img");
  await expect(page).not.toHaveTitle("뚫림");
});

test("아직 확인하지 않은 사업연도이면 목록과 결과에 알린다", async ({ page, api }) => {
  const item = verification({ year: 2026, newYear: 2026, errors: 0 });
  api
    .session(MEMBER)
    .on("GET /api/verifications", () => ({ items: [item], total: 1, size: 20 }))
    .on(`GET ${JOB}`, () => item)
    .on(`GET ${JOB}/result`, () => ({ ...CODE_RESULT, newYear: 2026 }));
  await page.goto("/list");
  await expect(page.getByText("2026 사업연도 공시 분석 및 규칙 반영 중")).toBeVisible();
  await page.goto(PAGE);
  await expect(page.getByText("2026 사업연도 공시의 특성을 분석해 규칙에 반영하고 있습니다.")).toBeVisible();
});

test("AI 분석의 남은 질문과 시간, 묻지 않은 항목의 수를 보인다", async ({ page, api }) => {
  let item = verification({ withModel: true, stage: "MODEL", state: "RUNNING", modelQuestions: 40, modelAsked: 10, secondsLeft: 170 });
  api.on(`GET ${JOB}`, () => item).on(`GET ${JOB}/result`, () => ({ ...CODE_RESULT, modelUnasked: 12 }));
  await page.goto(PAGE);
  await expect(page.getByText("질문 40개 중 10개 완료, 약 3분 남음.")).toBeVisible();
  await expect(page.getByText(/12개 항목은 .* 검증 불가로 표시됩니다/)).toBeVisible();
  item = verification({ withModel: true });
  await expect(page.getByText("질문 40개 중")).toHaveCount(0);
});

test("AI 분석이 끝나지 못하면 코드 검증 결과와 이유를 보이고 다시 시도하게 한다", async ({ page, api }) => {
  const reason = "AI 분석이 완료되지 않았습니다. 다시 실행하면 남은 분석부터 진행합니다.";
  api
    .session(MEMBER)
    .on(`GET ${JOB}`, () => verification({ withModel: true, modelFailure: reason }))
    .on(`GET ${JOB}/result`, () => CODE_RESULT)
    .on("POST /api/verifications", () => ({ id: "22222222-2222-4222-8222-222222222222" }));
  await page.goto(PAGE);
  await expect(page.getByText(reason)).toBeVisible();
  await expect(page.getByText("지적사항").first()).toBeVisible();
  await page.getByRole("button", { name: "AI 분석 다시 실행" }).click();
  await expect(page).toHaveURL(/22222222/);
  expect(api.sent[0]!.body).toMatchObject({ withModel: true });
});

test("AI가 이어서 일치한 계정과목에 AI 매칭이라고 적는다", async ({ page, api }) => {
  const [first, ...rest] = RESULT.matrix.rows;
  const cells = { ...first!.cells, audited: { verdict: "일치", issue: null, linked: true } };
  const matched = [{ rule: "audited-statement-amount", account: "현금및현금성자산", statement: "재무상태표", scope: "연결", target: "현금 및 현금성자산과 단기예금", path: ["감사보고서", "현금 및 현금성자산과 단기예금"], periods: [
    { period: "2025-12-31", reported: "18420000000", computed: "18420000000", difference: "0" },
    { period: "2024-12-31", reported: "15237000000", computed: "15236999500", difference: "500" },
  ] }];
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => ({ ...RESULT, matched, matrix: { ...RESULT.matrix, rows: [{ ...first, cells }, ...rest] } }));
  await page.goto("/filings/20260318000001");
  await expect(page.locator(".issue").first()).toBeVisible();
  await expect(page.getByText("현금 및 현금성자산과 단기예금")).toHaveCount(0);
  await page.getByRole("tab", { name: "대조표" }).or(page.getByRole("button", { name: "대조표" })).first().click();
  await expect(page.getByRole("row", { name: /^현금및현금성자산/ })).toContainText("AI 매칭");
  await expect(page.getByRole("heading", { name: "AI가 찾은 일치 항목 1" })).toBeVisible();
  await expect(page.getByText("감사보고서 > 현금 및 현금성자산과 단기예금")).toBeVisible();
  await expect(page.locator(".matched").getByText("18,420,000,000원")).toHaveCount(2);
  await expect(page.locator(".matched")).toContainText("15,236,999,500원");
  await expect(page.locator(".matched")).toContainText("일치, 단수차이 500원");
  await expect(page.locator(".matched-sheet").getByRole("link", { name: "DART에서 원문 보기" })).toHaveAttribute("href", /rcpNo=20260318000001/);
});

test("대조표의 필터에 드는 칸만 강조하고 누를 수 있다", async ({ page, isMobile }) => {
  await page.goto("/example?tab=matrix");
  const table = page.locator(".matrix");
  const pressable = table.locator("a:visible, button:visible");
  const vivid = table.locator(".cell:not(.faint):visible");
  const count = (isWanted: (cell: { verdict: string; issue: number | null }) => boolean) =>
    RESULT.matrix.rows
      .filter((row) => row.scope === "연결")
      .flatMap((row) => [...Object.values(row.cells), ...(isMobile ? [] : Object.values(row.before.cells))])
      .filter(isWanted).length;
  await expect(pressable).toHaveCount(count(() => true));

  const groupOf = (id: number | null) => RESULT.issues.find((issue) => issue.id === id)?.group;
  for (const [name, isWanted] of [
    ["금액 불일치", (cell) => groupOf(cell.issue) === "금액 의심"],
    ["차이 사유 확인", (cell) => groupOf(cell.issue) === "확인 필요"],
    ["검증 불가", (cell) => cell.verdict === "검증 불가"],
  ] as [string, (cell: { verdict: string; issue: number | null }) => boolean][]) {
    await page.getByRole("button", { name, exact: true }).click();
    expect(count(isWanted)).toBeGreaterThan(0);
    await expect(pressable).toHaveCount(count(isWanted));
    await expect(vivid).toHaveCount(count(isWanted));
  }
  await expect(vivid.first()).toHaveText(/검증 불가/);
  await table.getByRole("button", { name: "무형자산, 주석, 검증 불가" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("대조표에서 연결과 별도를 바꿔 본다", async ({ page }) => {
  await page.goto("/example?tab=matrix");
  await expect(page.getByRole("button", { name: "연결 지적 6건" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "별도 지적 1건" }).click();
  await expect(page.getByText("별도, 당기말(2025.12.31)")).toBeVisible();
  await page.getByRole("link", { name: "판매비와관리비, 오류" }).click();
  await expect(page).toHaveURL(/issue=2/);
});

test("고른 필터의 지적이 별도의 전기에만 있으면 그쪽을 보인다", async ({ page, api, isMobile }) => {
  const { matrix } = RESULT;
  // "차이 사유 확인"은 별도의 전기에만 두고, 표에 없는 지적을 하나 만든다.
  const rows = matrix.rows
    .filter((row) => !["현금및현금성자산", "기타유동자산"].includes(row.account))
    .map((row) => (row.scope === "별도" && row.account === "재고자산" ? { ...row, before: { ...row.before, cells: { xbrl: { verdict: "검토 필요", issue: 7, issues: [7], others: 0 } } } } : row));
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => ({ ...RESULT, matrix: { ...matrix, rows } }));
  await page.goto("/filings/20260318000001?tab=matrix");
  await expect(page.getByText("이 표에 표시되지 않은 지적사항 1건")).toBeVisible();
  await page.getByRole("button", { name: "차이 사유 확인", exact: true }).click();
  await expect(page.locator(".cell:not(.faint):visible")).toHaveCount(1);
  await expect(page.getByRole("link", { name: "재고자산, 전기, 검토 필요" })).toBeVisible();
  if (isMobile) await expect(page.getByRole("button", { name: /^전기 지적/ })).toHaveAttribute("aria-pressed", "true");
  // 그 필터에 드는 칸이 없는 쪽으로 바꾸면 전체를 보인다.
  await page.getByRole("button", { name: /^연결 지적/ }).click();
  await expect(page.getByRole("button", { name: "전체", exact: true })).toHaveAttribute("aria-pressed", "true");
});

test("대조표에서 반올림하면 같아 보이는 칸에는 차이를 원으로 적는다", async ({ page, api }) => {
  const amount = RESULT.matrix.rows.find((row) => row.cells.audited?.issue === 7)!.amount!;
  const near = String(BigInt(amount) - 30_190n);
  const issues = RESULT.issues.map((issue) =>
    issue.id === 7 ? { ...issue, periods: issue.periods.map((period) => ({ ...period, reported: amount, computed: near, difference: "30190" })) } : issue,
  );
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => ({ ...RESULT, issues }));
  await page.goto("/filings/20260318000001?tab=matrix");
  const cell = page.getByRole("link", { name: "기타유동자산, 검토 필요, 차이 30,190원" });
  await expect(cell.locator(".num")).toHaveText("30,190원");
  await expect(cell.locator(".won")).toBeVisible();
  expect(await cell.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await expect(page.getByText("차이를 원 단위로 표시")).toBeVisible();
});

test("예전에 저장한 결과의 대조표도 연다", async ({ page, api }) => {
  const { matrix } = RESULT;
  const rows = matrix.rows
    .filter((row) => row.scope === "연결")
    .map(({ account, amount, cells }) => ({ account, amount, cells: Object.fromEntries(Object.entries(cells).map(([key, { verdict, issue, others }]) => [key, { verdict, issue, others }])) }));
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => ({ ...RESULT, matrix: { ...matrix, rows } }));
  await page.goto("/filings/20260318000001?tab=matrix");
  await expect(page.getByRole("link", { name: "이익잉여금, 오류" })).toBeVisible();
  await expect(page.getByRole("button", { name: /지적 \d+건/ })).toHaveCount(0);
  await expect(page.getByText("이 표에 표시되지 않은 지적사항 1건")).toBeVisible();
});

test("이상한 판정을 알린다", async ({ page, api }) => {
  api
    .on(`GET ${FILING}`, () => ({ ...verification(), company: "으라차차전자" }))
    .on(`GET ${FILING}/result`, () => RESULT)
    .on("POST /api/reports", () => undefined);
  await page.goto("/filings/20260318000001");
  await page.locator(".issue").first().click();
  // 목록에도 같은 단추가 있어, 지적 화면으로 바뀐 뒤에 누른다.
  await expect(page.getByRole("region", { name: "계산" })).toBeVisible();
  await page.getByRole("button", { name: "판정 신고" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "보내기" })).toBeDisabled();
  await dialog.getByLabel("신고 내용").fill("원문의 금액과 다릅니다");
  await dialog.getByRole("button", { name: "보내기" }).click();
  await expect(page.getByRole("status")).toContainText("고맙습니다");
  expect(api.sent.at(-1)?.body).toMatchObject({ rceptNo: "20260318000001", note: "원문의 금액과 다릅니다", rule: expect.any(String), item: expect.any(String) });
  await page.goto("/example");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("button", { name: "판정 신고" })).toHaveCount(0);
});
