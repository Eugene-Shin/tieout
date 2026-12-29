import { ANONYMOUS, expect, MEMBER, problem, RESULT, test, verification } from "./api";

const JOB = `/api/verifications/${verification().id}`;

test("회사 이름을 골라 검증을 요청한다", async ({ page, api }) => {
  api
    .on("GET /api/companies", () => [{ corpCode: "00000001", name: "예시전자", stockCode: "000001" }])
    .on("POST /api/verifications", () => ({ id: verification().id }))
    .on(`GET ${JOB}`, () => verification())
    .on(`GET ${JOB}/result`, () => RESULT);
  await page.goto("/");
  await page.getByRole("combobox", { name: "회사명" }).fill("예시");
  await page.getByRole("option", { name: /예시전자/ }).click();
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page).toHaveURL(/\/results\//);
  expect(api.sent[0]!.body).toMatchObject({ company: "예시전자", corpCode: "00000001", report: "ANNUAL", withModel: false });
});

test("비워 두고 누르면 예시를 연다", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page).toHaveURL(/\/example/);
});

test("접수번호가 짧으면 보내지 않고, 서버가 거절하면 이유를 보인다", async ({ page, api }) => {
  api.on("POST /api/verifications", () => problem(429, "오늘 검증할 수 있는 건수를 모두 썼습니다."));
  await page.goto("/");
  await page.getByRole("button", { name: "접수번호" }).click();
  await page.getByRole("textbox", { name: "접수번호" }).fill("2026");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("접수번호 14자리를 입력해 주세요.")).toBeVisible();
  expect(api.sent).toEqual([]);
  await page.getByRole("textbox", { name: "접수번호" }).fill("20260318000001");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("오늘 검증할 수 있는 건수를 모두 썼습니다.")).toBeVisible();
});

test("1분기, 반기, 3분기보고서도 올해 것까지 고른다", async ({ page, api }) => {
  await page.clock.setFixedTime("2026-12-29T03:00:00Z");
  api.on("POST /api/verifications", () => problem(422, "공시를 찾을 수 없습니다."));
  await page.goto("/");
  const report = page.locator("select").nth(1);
  await expect(report.locator("option")).toHaveText(["사업보고서", "1분기보고서", "반기보고서", "3분기보고서"]);
  await expect(page.locator("select").first().locator("option").first()).toHaveText("2025");
  await page.getByRole("combobox", { name: "회사명" }).fill("예시전자");
  await report.selectOption("HALF");
  await page.locator("select").first().selectOption("2026");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("공시를 찾을 수 없습니다.")).toBeVisible();
  expect(api.sent[0]!.body).toMatchObject({ company: "예시전자", year: 2026, report: "HALF" });
});

test("여러 건은 로그인한 뒤에 이어서 등록한다", async ({ page, api }) => {
  api.on("POST /api/verifications/batch", () => undefined).on("GET /api/verifications", () => ({ items: [], total: 0, size: 20 }));
  await page.goto("/?tab=many");
  await page.getByLabel("회사명 (한 줄에 하나)").fill("예시전자\n예시화학\n예시전자\n");
  await page.getByRole("button", { name: "2건 검증하기" }).click();
  await expect(page.getByText("여러 건을 검증하려면 로그인이 필요합니다.")).toBeVisible();
  expect(api.sent).toEqual([]);
  api.session(MEMBER);
  await page.goto("/list");
  await expect.poll(() => api.sent.length).toBe(1);
  expect(api.sent[0]!.body).toMatchObject({ targets: [{ company: "예시전자" }, { company: "예시화학" }] });
});

test("공시 전 파일은 결과를 보여 주고 화면을 떠나면 남기지 않는다", async ({ page, api }) => {
  api.on("POST /api/uploads", () => RESULT);
  await page.goto("/");
  await page.getByRole("button", { name: "공시 전 파일" }).click();
  await page.locator("input[type=file]").setInputFiles({ name: "xbrl.zip", mimeType: "application/zip", buffer: Buffer.from("PK") });
  await page.getByLabel("위 내용을 확인했습니다.").check();
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page).toHaveURL(/\/file/);
  await expect(page.getByText(/파일은 삭제했습니다/)).toBeVisible();
  await expect(page.getByRole("button", { name: "AI 분석하기" })).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]))).not.toContain("지적");
  await page.getByRole("link", { name: "규칙", exact: true }).first().click();
  await expect(page).toHaveURL(/\/rules/);
  await page.goBack();
  await expect(page).toHaveURL(/\/$/);
});

test("비교한 것이 없으면 지적사항이 없다고 하지 않는다", async ({ page, api }) => {
  const nothing = { ...RESULT, issues: [], consistent: [], matrix: null, counts: { consistent: 0, issues: 0, errors: 0, unverifiable: 3 } };
  api.on("POST /api/uploads", () => nothing);
  await page.goto("/");
  await page.getByRole("button", { name: "공시 전 파일" }).click();
  const file = (name: string) => ({ name, mimeType: "application/octet-stream", buffer: Buffer.from("PK") });
  await page.locator("input[type=file]").setInputFiles(["1.dsd", "2.dsd", "3.dsd", "4.zip", "5.zip"].map(file));
  await page.getByLabel("위 내용을 확인했습니다.").check();
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("파일은 네 개까지 올릴 수 있습니다.")).toBeVisible();
  await page.locator("input[type=file]").setInputFiles(["1.dsd", "2.dsd", "3.dsd"].map(file));
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("비교할 수 있는 금액이 없어 판정하지 않았습니다.")).toBeVisible();
  await expect(page.getByText("지적사항이 없습니다.")).toHaveCount(0);
});

test("읽지 못한 파일은 검증 불가와 이유를 보인다", async ({ page, api }) => {
  api.on("POST /api/uploads", () => problem(422, "XBRL 파일을 읽을 수 없습니다."));
  await page.goto("/");
  await page.getByRole("button", { name: "공시 전 파일" }).click();
  await page.locator("input[type=file]").setInputFiles({ name: "xbrl.zip", mimeType: "application/zip", buffer: Buffer.from("PK") });
  await page.getByLabel("위 내용을 확인했습니다.").check();
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.locator("p[role=alert]")).toHaveText("검증 불가 XBRL 파일을 읽을 수 없습니다.");
});

test("서버에 닿지 않아도 예시는 열린다", async ({ page, api }) => {
  api.on("GET /api/session", () => problem(503, "점검 중입니다."));
  await page.goto("/");
  await page.getByRole("link", { name: /으라차차전자/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("으라차차전자");
});

test("규칙마다 근거 문서를 보인다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  await page.goto("/rules");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("규칙");
});

test("외부 모델을 쓰는 동안 공시 내용이 어디로 전송되는지 알린다", async ({ page, api }) => {
  api.session({ ...MEMBER, modelProvider: "Google" });
  await page.goto("/");
  await expect(page.getByText("테스트 중인 서비스입니다.")).toBeVisible();
  await expect(page.getByText(/외부\(Google\)로 전송/)).toBeVisible();
  await page.getByRole("button", { name: "여러 건" }).click();
  await expect(page.getByText(/외부\(Google\)로 전송/)).toBeVisible();
  api.session(MEMBER);
  await page.goto("/");
  await expect(page.getByRole("button", { name: "검증하기" })).toBeVisible();
  await expect(page.getByText("테스트 중인 서비스입니다.")).toHaveCount(0);
});

test("첫 화면에서 이용약관을 연다", async ({ page, api }) => {
  api.session({ ...ANONYMOUS, modelProvider: "Google" });
  await page.goto("/");
  await page.getByRole("link", { name: "이용약관" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("이용약관");
  await expect(page.getByText("만 18세 이상")).toBeVisible();
});

test("공시 전 파일은 어디로 전송되는지 확인해야 올릴 수 있다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  await page.goto("/");
  await page.getByRole("button", { name: "공시 전 파일" }).click();
  await expect(page.getByText(/호주 시드니에 있는 서버로 전송됩니다/)).toBeVisible();
  await expect(page.getByRole("button", { name: "검증하기" })).toBeDisabled();
  await page.getByLabel("위 내용을 확인했습니다.").check();
  await expect(page.getByRole("button", { name: "검증하기" })).toBeEnabled();
});
