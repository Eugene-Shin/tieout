import { CODE_RESULT, expect, problem, RESULT, test, verification } from "./api";

const FILING = "/api/filings/20260318000001";
const { details: DETAILS, ...SAVED } = RESULT;
const NARROW = 700;

test("대조표의 일치와 검증 불가 칸을 열면 비교한 금액과 위치를 보인다", async ({ page }) => {
  await page.goto("/example?tab=matrix");
  await page.getByRole("button", { name: "매출채권, 주석, 일치" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading")).toHaveText("매출채권 주석, 연결, 당기");
  await expect(dialog.getByRole("row", { name: /재무제표/ })).toContainText("31,745");
  await expect(dialog).toContainText("주석 8 매출채권 > 당기말");
  await dialog.getByRole("button", { name: "닫기" }).click();
  await expect(dialog).toHaveCount(0);
  await page.getByRole("button", { name: "무형자산, 주석, 검증 불가" }).click();
  await expect(dialog).toContainText("XBRL로 태깅한 주석에서");
  await expect(dialog).toContainText("XBRL 금액 대사 일치(당기말, 전기말)");
  await expect(dialog.getByRole("row", { name: /전기말\(2024/ })).toContainText("11,960");
});

test("한 칸에 사유가 여럿이면 수를 보이고 모두 연다", async ({ page, api }) => {
  const { matrix } = RESULT;
  const place = matrix.rows.findIndex((row) => row.account === "무형자산");
  const rows = matrix.rows.map((row, index) => (index === place ? { ...row, cells: { ...row.cells, audited: { verdict: "불일치 가능성", issue: 3, others: 2 } } } : row));
  const cells = DETAILS.cells.map((row, index) => (index === place ? { ...row, audited: { issues: [3, 7], items: [DETAILS.items.findIndex((item) => item.verdict === "검증 불가")] } } : row));
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => ({ ...SAVED, matrix: { ...matrix, rows } }))
    .on(`GET ${FILING}/details`, () => ({ ...DETAILS, cells }));
  await page.goto("/filings/20260318000001?tab=matrix");
  const cell = page.getByRole("button", { name: "무형자산, 불일치 가능성 외 2건" });
  await expect(cell).toContainText("외 2건");
  await cell.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("link")).toHaveCount(2);
  await expect(dialog.getByText("검증 불가")).toBeVisible();
  await dialog.getByRole("link").first().click();
  await expect(page).toHaveURL(/issue=3/);
});

test("일치한 비교를 모두 보고 계정과목으로 찾는다", async ({ page }) => {
  await page.goto("/example?tab=matrix");
  await page.getByRole("link", { name: "일치 171건 전체 보기" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("일치 171");
  await page.getByText("XBRL 금액 대사").click();
  await expect(page.locator(".item-detail:visible")).toHaveCount(50);
  await page.getByRole("button", { name: /더 보기/ }).click();
  await expect(page.locator(".item-detail:visible")).toHaveCount(96);
  await page.getByRole("searchbox", { name: "계정과목 검색" }).fill("매출 채권");
  await expect(page.locator(".item-detail:visible").first()).toBeVisible();
  for (const row of await page.locator(".item-detail b").all()) await expect(row).toHaveText("매출채권");
  await page.getByRole("searchbox", { name: "계정과목 검색" }).fill("없는 이름");
  await expect(page.getByText("검색한 계정과목이 없습니다.")).toBeVisible();
  await page.getByRole("link", { name: "대조표" }).click();
  await expect(page).toHaveURL(/tab=matrix$/);
});

test("검증 불가는 사유를 열면 금액과 위치를 보이고 나머지를 더 불러온다", async ({ page, api }) => {
  let read = 0;
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => SAVED)
    .on(`GET ${FILING}/details`, () => (read++, DETAILS));
  await page.goto("/filings/20260318000001");
  await expect(page.getByRole("link", { name: /전체 보기/ })).toBeVisible();
  // 커서 볼 때만 읽는다.
  expect(read).toBe(0);
  await page.getByRole("button", { name: /검증 불가/ }).click();
  await page.getByText("세부 금액을 주석에서 찾지 못함").click();
  await expect(page.locator(".item-detail:visible")).toHaveCount(20);
  await page.getByRole("button", { name: "더 보기 (3건 남음)" }).click();
  await expect(page.locator(".item-detail:visible")).toHaveCount(23);
  await page.locator(".item-detail:visible").first().click();
  await expect(page.getByRole("row", { name: /당기말\(2025/ })).toContainText("XBRL 302행");
  expect(read).toBe(1);
});

test("전에 저장한 결과에는 목록이 없어 이름만 보인다", async ({ page, api }) => {
  api.on(`GET ${FILING}`, () => verification()).on(`GET ${FILING}/result`, () => ({ ...SAVED, detailsKey: undefined }));
  await page.goto("/filings/20260318000001?tab=matrix");
  await expect(page.getByRole("img", { name: "일치" }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: /, 일치$/ })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /전체 보기/ })).toHaveCount(0);
  await page.getByRole("button", { name: /검증 불가 36/ }).click();
  await page.getByText("세부 금액을 주석에서 찾지 못함").click();
  await expect(page.getByText(/^현금및현금성자산 \(연결\), /)).toBeVisible();
});

test("목록을 읽지 못하면 이유를 보이고 엑셀을 반쪽으로 만들지 않는다", async ({ page, api }) => {
  api
    .on(`GET ${FILING}`, () => verification())
    .on(`GET ${FILING}/result`, () => ({ ...SAVED, model: CODE_RESULT.model }))
    .on(`GET ${FILING}/details`, () => problem(500, "잠시 뒤 다시 시도해 주세요."));
  await page.goto("/filings/20260318000001?tab=matrix");
  await page.getByRole("button", { name: "매출채권, 주석, 일치" }).click();
  await expect(page.getByRole("dialog")).toContainText("잠시 뒤 다시 시도해 주세요.");
  api.on(`GET ${FILING}/details`, () => ({ ...DETAILS, key: "다른 검증" }));
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(page.getByRole("dialog")).toContainText("검증 결과가 새로 바뀌었습니다.");
  api.on(`GET ${FILING}/details`, () => DETAILS);
  await page.getByRole("button", { name: "다시 시도" }).click();
  await expect(page.getByRole("dialog")).toContainText("31,745");
  await page.getByRole("button", { name: "닫기" }).click();
  api.on(`GET ${FILING}/details`, () => problem(500, "잠시 뒤 다시 시도해 주세요."));
  await page.reload();
  await page.getByRole("button", { name: "결과 내려받기" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "잠시 뒤" })).toBeVisible();
});

test("좁은 화면에서도 분류와 금액이 모두 보인다", async ({ page }) => {
  await page.goto("/example?tab=matrix");
  const width = page.viewportSize()!.width;
  for (const button of await page.locator(".filter").all()) {
    const box = (await button.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(width);
  }
  const amount = page.getByRole("row", { name: /^매출채권/ }).getByText("31,745", { exact: true });
  await expect(amount.filter({ visible: true })).toHaveCount(1);
  await expect(page.locator("tbody .under").first())[width <= NARROW ? "toBeVisible" : "toBeHidden"]();
  // 백만원 단위로 수백조원인 금액도 한 줄에 들어간다.
  const cut = await page.locator("tbody .under").first().evaluate((under) => {
    under.textContent = "-566,942,110";
    return under.scrollWidth > under.clientWidth || under.clientHeight > 16;
  });
  expect(cut).toBe(false);
});
