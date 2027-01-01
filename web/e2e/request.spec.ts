import { createHash } from "node:crypto";
import type { Page } from "@playwright/test";
import { yearsAt } from "../src/lib/years";
import { ANONYMOUS, CODE_RESULT, expect, type FakeApi, MEMBER, problem, RESULT, test, UNMATCHED_RESULT, verification } from "./api";

const JOB = `/api/verifications/${verification().id}`;
const company = (name: string, stockCode: string, delisted = false) => ({ corpCode: `00${stockCode}`, name, stockCode, delisted });
const EMPTY_LIST = () => ({ items: [], total: 0, size: 20 });

test("회사 이름을 골라 검증을 요청한다", async ({ page, api }) => {
  api
    .on("GET /api/companies", () => [{ corpCode: "00000001", name: "예시전자", stockCode: "000001", delisted: false }])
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

test("좁은 휴대폰에서도 위쪽 메뉴가 넘치지 않는다", async ({ page, api }) => {
  await page.setViewportSize({ width: 320, height: 600 });
  await page.goto("/");
  const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  await expect(page.locator(".top").getByRole("link", { name: "로그인" })).toBeVisible();
  expect(await overflow()).toBe(0);
  api.session(MEMBER).on("GET /api/notices", () => []);
  await page.reload();
  await page.locator(".top").getByRole("link", { name: "공지사항" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "공지사항" })).toBeVisible();
  expect(await overflow()).toBe(0);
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
  await expect(page.getByText("접수번호는 14자리입니다. 지금 4자리입니다.")).toBeVisible();
  expect(api.sent).toEqual([]);
  await page.getByRole("textbox", { name: "접수번호" }).fill("20260318000001");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("오늘 검증할 수 있는 건수를 모두 썼습니다.")).toBeVisible();
});

test("1분기, 반기, 3분기보고서도 올해 것까지 고른다", async ({ page, api }) => {
  // 올해는 서버가 정하므로 브라우저의 시계로 고정할 수 없다.
  const { current: thisYear, filed } = yearsAt(new Date());
  api
    .on("POST /api/companies/check", () => [{ company: company("예시전자", "000001"), candidates: [] }])
    .on("POST /api/verifications", () => problem(422, "공시를 찾을 수 없습니다."));
  await page.goto("/");
  const report = page.locator("select").nth(1);
  await expect(report.locator("option")).toHaveText(["사업보고서", "1분기보고서", "반기보고서", "3분기보고서"]);
  await expect(page.locator("select").first().locator("option").first()).toHaveText(String(thisYear - 1));
  await expect(page.getByLabel("사업연도")).toHaveValue(String(filed));
  await page.getByRole("combobox", { name: "회사명" }).fill("예시전자");
  await report.selectOption("HALF");
  await page.locator("select").first().selectOption(String(thisYear));
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("공시를 찾을 수 없습니다.")).toBeVisible();
  expect(api.sent[1]!.body).toMatchObject({ company: "예시전자", corpCode: "00000001", year: thisYear, report: "HALF" });
});

/** 클립보드에 있던 글을 칸에 붙여 넣는다. */
const paste = (page: Page, name: string, text: string) =>
  page.getByLabel(name, { exact: true }).evaluate((input, text) => {
    const clipboardData = new DataTransfer();
    clipboardData.setData("text", text);
    input.dispatchEvent(new ClipboardEvent("paste", { clipboardData, bubbles: true, cancelable: true }));
  }, text);
const written = (page: Page) => page.locator(".request-line input").evaluateAll((all) => all.map((one) => (one as HTMLInputElement).value));

test("로그인하지 않고 +를 누르면 물어본 뒤 로그인하러 가고, 돌아오면 적던 것과 새 줄을 보인다", async ({ page, api }) => {
  await page.goto("/");
  await page.getByLabel("회사명", { exact: true }).fill("예시전자");
  await page.getByLabel("사업연도").selectOption("2023");
  await expect(page.getByText(/로그인/).and(page.locator("form *"))).toHaveCount(0);
  await page.getByRole("button", { name: "회사 추가" }).click();
  const dialog = page.getByRole("dialog", { name: "로그인이 필요합니다" });
  await expect(dialog).toContainText("여러 건을 한 번에 검증하려면 로그인해 주세요. 입력한 내용은 로그인한 뒤에도 남아 있습니다.");
  await dialog.getByRole("button", { name: "닫기" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL("/");
  await expect(page.getByLabel("회사명", { exact: true })).toHaveValue("예시전자");
  await page.getByRole("button", { name: "회사 추가" }).click();
  await dialog.getByRole("button", { name: "로그인" }).click();
  await expect(page.getByText("여러 건을 검증하려면 로그인이 필요합니다.")).toBeVisible();
  // 로그인하지 않고 돌아와도 적던 것은 남는다.
  await page.goBack();
  await expect(page.getByLabel("회사명", { exact: true })).toHaveValue("예시전자");
  await page.getByRole("button", { name: "회사 추가" }).click();
  await dialog.getByRole("button", { name: "로그인" }).click();
  await expect(page).toHaveURL(/\/login/);
  api.session(MEMBER);
  await page.goto("/login?next=/");
  await expect(page.getByLabel("회사명 2", { exact: true })).toBeFocused();
  expect(await written(page)).toEqual(["예시전자", ""]);
  await expect(page.getByLabel("사업연도")).toHaveValue("2023");
  expect(api.sent).toEqual([]);
});

test("로그인하지 않고 여러 줄을 붙여 넣어도 로그인한 뒤에 이어진다", async ({ page, api }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "회사 추가" })).toBeEnabled();
  await paste(page, "회사명", "예시전자\n예시화학");
  await page.getByRole("dialog").getByRole("button", { name: "닫기" }).click();
  expect(await written(page)).toEqual(["예시전자"]);
  await page.getByLabel("회사명", { exact: true }).fill("");
  await paste(page, "회사명", "예시전자\n예시화학");
  await page.getByRole("dialog").getByRole("button", { name: "로그인" }).click();
  await expect(page).toHaveURL(/\/login/);
  api.session(MEMBER);
  await page.goto("/");
  await expect(page.getByLabel("회사명 3", { exact: true })).toBeFocused();
  expect(await written(page)).toEqual(["예시전자", "예시화학", ""]);
});

test("로그인 서비스가 없으면 로그인하러 보내지 않고 이유를 보인다", async ({ page, api }) => {
  api.session({ ...ANONYMOUS, providers: [] });
  await page.goto("/");
  await page.getByLabel("회사명", { exact: true }).fill("예시전자");
  await page.getByRole("button", { name: "회사 추가" }).click();
  await expect(page.getByText("지금은 로그인을 이용할 수 없어 한 건씩만 검증할 수 있습니다.")).toBeVisible();
  await expect(page.getByLabel("회사명", { exact: true })).toHaveValue("예시전자");
  await expect(page).toHaveURL("/");
});

test("로그인했는지 읽기 전에는 줄을 더하지 않는다", async ({ page, api }) => {
  let open = () => undefined as void;
  const read = new Promise<void>((resolve) => (open = resolve));
  api.on("GET /api/session", () => read.then(() => MEMBER));
  await page.goto("/");
  await expect(page.getByRole("button", { name: "회사 추가" })).toBeDisabled();
  open();
  await page.getByRole("button", { name: "회사 추가" }).click();
  await expect(page.getByLabel("회사명 2", { exact: true })).toBeFocused();
});

test("틀린 줄마다 이유와 추천을 보이고, 모두 고쳐야 등록한다", async ({ page, api }) => {
  api
    .session(MEMBER)
    .on("POST /api/companies/check", () => [
      { company: company("예시전자", "000001"), candidates: [] },
      { company: null, candidates: [company("예시화학", "000002")] },
      { company: null, candidates: [company("같은이름", "000004"), company("같은이름", "000005", true)] },
      { company: null, candidates: [] },
      { company: company("예시전자", "000001"), candidates: [] },
    ])
    .on("POST /api/verifications/batch", () => undefined)
    .on("GET /api/verifications", EMPTY_LIST);
  await page.goto("/");
  await paste(page, "회사명", "예시 전자\r\n예시화확\t000002\r\n\r\n같은이름\r\n없는회사\r\n000001\r\n예시화확\r\n");
  expect(await written(page)).toEqual(["예시 전자", "예시화확", "같은이름", "없는회사", "000001"]);
  await page.getByRole("button", { name: "5건 검증하기" }).click();
  await expect(page.getByText("5건 중 3건을 고쳐 주세요.")).toBeVisible();
  await expect(page.getByLabel("회사명 2", { exact: true })).toBeFocused();
  await expect(page.getByLabel("회사명 2", { exact: true })).toHaveAccessibleDescription("찾을 수 없습니다. 이 회사를 찾으시나요?");
  await expect(page.getByLabel("회사명 3", { exact: true })).toHaveAccessibleDescription(/이름이 같은 회사가 여러 곳/);
  await expect(page.getByText("종목코드로 적어 주세요.")).toBeVisible();
  await page.getByRole("button", { name: /예시화학/ }).click();
  await expect(page.getByLabel("회사명 2", { exact: true })).toHaveValue("예시화학");
  await page.getByRole("button", { name: /같은이름 000004/ }).click();
  await page.getByRole("button", { name: "회사명 4 지우기" }).click();
  expect(await written(page)).toEqual(["예시전자", "예시화학", "같은이름", "예시전자"]);
  await page.getByRole("button", { name: "4건 검증하기" }).click();
  await expect(page.getByText("3건을 등록했습니다. 같은 회사를 적은 줄은 한 건으로 합쳤습니다.")).toBeVisible();
  expect(api.sent.map(({ path }) => path)).toEqual(["/api/companies/check", "/api/verifications/batch"]);
  expect(api.sent[1]!.body).toMatchObject({ targets: [{ corpCode: "00000001" }, { corpCode: "00000002" }, { corpCode: "00000004" }] });
  await page.reload();
  await expect(page.getByRole("heading", { name: "검증 목록" })).toBeVisible();
  await expect(page.getByText("등록했습니다.")).toHaveCount(0);
  await page.getByRole("link", { name: "새 검증 등록" }).click();
  await expect(page.getByLabel("회사명", { exact: true })).toBeVisible();
});

test("추가 버튼은 넓은 화면에서 마지막 줄 오른쪽에, 좁은 화면에서 아래에 있다", async ({ page, api }) => {
  api.session(MEMBER).on("POST /api/companies/check", () => [{ company: null, candidates: [] }]);
  await page.goto("/");
  const add = page.getByRole("button", { name: "회사 추가" });
  const place = async (name: string) => ({ input: (await page.getByLabel(name, { exact: true }).boundingBox())!, button: (await add.boundingBox())! });
  const isWide = page.viewportSize()!.width > 700;
  const beside = ({ input, button }: Awaited<ReturnType<typeof place>>) => button.x >= input.x + input.width && button.y < input.y + input.height;
  const one = await place("회사명");
  await expect(add).toHaveText("");
  expect(Math.min(one.button.width, one.button.height)).toBeGreaterThanOrEqual(44);
  expect(beside(one)).toBe(isWide);
  await page.getByLabel("회사명", { exact: true }).fill("없는회사");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("종목코드로 적어 주세요.")).toBeVisible();
  if (isWide) expect((await place("회사명")).button).toEqual(one.button);
  await add.click();
  const two = await place("회사명 2");
  expect(beside(two)).toBe(isWide);
  if (isWide) {
    const remove = (await page.getByRole("button", { name: "회사명 2 지우기" }).boundingBox())!;
    expect(remove.x + remove.width).toBeLessThanOrEqual(two.button.x);
    expect(two.button.x).toBe(one.button.x);
  }
});

test("한 건도 이름이 틀리면 검증하지 않고 추천을 보인다", async ({ page, api }) => {
  api
    .on("POST /api/companies/check", () => [{ company: null, candidates: [company("예시전자", "000001")] }])
    .on("POST /api/verifications", () => ({ id: verification().id }))
    .on(`GET ${JOB}`, () => verification())
    .on(`GET ${JOB}/result`, () => RESULT);
  await page.goto("/");
  await page.getByLabel("회사명", { exact: true }).fill("예시젼자");
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page.getByText("찾을 수 없습니다. 이 회사를 찾으시나요?")).toBeVisible();
  await page.getByRole("button", { name: /예시전자 000001/ }).click();
  await expect(page.getByText("찾을 수 없습니다.")).toHaveCount(0);
  await page.getByRole("button", { name: "검증하기" }).click();
  await expect(page).toHaveURL(/\/results\//);
  expect(api.sent.map(({ path }) => path)).toEqual(["/api/companies/check", "/api/verifications"]);
});

test("접수번호도 여러 줄을 붙여 넣고, 자릿수가 틀린 줄을 고쳐야 등록한다", async ({ page, api }) => {
  api.session(MEMBER).on("POST /api/verifications/batch", () => undefined).on("GET /api/verifications", EMPTY_LIST);
  await page.goto("/");
  await page.getByRole("button", { name: "접수번호", exact: true }).click();
  await paste(page, "접수번호", "20260310002820\n2026031000282\n202603100028201");
  await page.getByRole("button", { name: "3건 검증하기" }).click();
  await expect(page.getByText("지금 13자리입니다.")).toBeVisible();
  await expect(page.getByText("지금 15자리입니다.")).toBeVisible();
  expect(api.sent).toEqual([]);
  await page.getByLabel("접수번호 2", { exact: true }).fill("20260310002821");
  await page.getByRole("button", { name: "접수번호 3 지우기" }).click();
  await page.getByRole("button", { name: "2건 검증하기" }).click();
  await expect(page).toHaveURL(/\/list/);
  expect(api.sent[0]!.body).toMatchObject({ targets: [{ rceptNo: "20260310002820" }, { rceptNo: "20260310002821" }] });
});

for (const session of [MEMBER, ANONYMOUS]) {
  test(`50건이 넘으면 앞의 50건만 넣고 알린다: ${session.logins ? "로그인한 뒤" : "로그인하기 전"}`, async ({ page, api }) => {
    api.session(session);
    await page.goto("/");
    await expect(page.getByRole("button", { name: "회사 추가" })).toBeEnabled();
    await paste(page, "회사명", Array.from({ length: 53 }, (_, index) => `회사${index}`).join("\n"));
    if (!session.logins) {
      await page.getByRole("dialog").getByRole("button", { name: "로그인" }).click();
      await expect(page).toHaveURL(/\/login/);
      api.session(MEMBER);
      await page.goto("/");
    }
    await expect(page.getByText("50건까지 등록할 수 있어 3건은 넣지 않았습니다.")).toBeVisible();
    expect(await written(page)).toHaveLength(50);
    await expect(page.getByRole("button", { name: "회사 추가" })).toHaveCount(0);
    await page.getByRole("button", { name: "회사명 50 지우기" }).click();
    await expect(page.getByRole("button", { name: "회사 추가" })).toBeEnabled();
  });
}

test("공시 전 파일은 결과를 보여 주고 화면을 떠나면 남기지 않는다", async ({ page, api }) => {
  api.on("POST /api/uploads", () => RESULT);
  await page.goto("/");
  await page.getByRole("button", { name: "공시 전 파일" }).click();
  await page.locator("input[type=file]").setInputFiles({ name: "xbrl.zip", mimeType: "application/zip", buffer: Buffer.from("PK") });
  await page.getByLabel(/위 내용을 확인했습니다/).check();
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
  await page.getByLabel(/위 내용을 확인했습니다/).check();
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
  await page.getByLabel(/위 내용을 확인했습니다/).check();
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
  await expect(page.getByText(/코드 검증 결과를 먼저 보여 주며, AI 분석은 한 시간 넘게 걸릴 수 있습니다\./)).toBeVisible();
  await expect(page.getByText(/AI 분석 수행 시 .+외부\(Google\)로 전송.+공시 전 파일은 Google에 전송하지 않습니다\./)).toBeVisible();
  api.session({ ...MEMBER, modelProvider: "Google", draftAnalysis: true });
  await page.goto("/");
  await expect(page.getByText(/공시 전 파일은 따로 동의할 때만 Google에 전송합니다\./)).toBeVisible();
  api.session(MEMBER);
  await page.goto("/");
  await expect(page.getByRole("button", { name: "검증하기" })).toBeVisible();
  await expect(page.getByText("테스트 중인 서비스입니다.")).toHaveCount(0);
});

/** 약관과 처리방침에서 제목이 아닌데 굵게 보이는 글. */
const boldBody = (page: Page) =>
  page.locator(".terms :not(h1, h2, h3)").evaluateAll((all) => all.filter((one) => Number(getComputedStyle(one).fontWeight) > 400).map((one) => one.textContent));

test("화면 아래에서 이용약관과 개인정보 처리방침을 연다", async ({ page, api }) => {
  api.session({ ...ANONYMOUS, modelProvider: "Google" });
  await page.goto("/");
  await page.getByRole("link", { name: "이용약관" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("이용약관");
  await expect(page.getByText("서비스는 만 18세 이상인 자만 이용할 수 있습니다. 유럽경제지역")).toBeVisible();
  expect(await boldBody(page)).toEqual([]);
  await page.getByRole("link", { name: "개인정보 처리방침" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("개인정보 처리방침");
  expect(await boldBody(page)).toEqual([]);
  await expect(page.getByRole("contentinfo").getByRole("link", { name: "tieout.help@gmail.com" })).toHaveAttribute("href", "mailto:tieout.help@gmail.com");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("공시 전 파일은 어디로 전송되는지 확인해야 올릴 수 있다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  await page.goto("/");
  await page.getByRole("button", { name: "공시 전 파일" }).click();
  await expect(page.getByText(/호주 시드니에 있는 서버로 전송됩니다/)).toBeVisible();
  await expect(page.getByText("AI 분석 제외")).toBeVisible();
  await expect(page.getByRole("button", { name: "검증하기" })).toBeDisabled();
  await page.getByLabel(/위 내용을 확인했습니다/).check();
  await expect(page.getByRole("button", { name: "검증하기" })).toBeEnabled();
});

test.describe("공시 전 파일의 AI 분석", () => {
  const open = async (page: Page) => {
    await page.goto("/");
    await page.getByRole("button", { name: "공시 전 파일" }).click();
    await page.locator("input[type=file]").setInputFiles({ name: "xbrl.zip", mimeType: "application/zip", buffer: Buffer.from("PK") });
    await page.getByLabel(/위 내용을 확인했습니다/).check();
    await page.getByRole("button", { name: "검증하기" }).click();
  };
  const sha = (text: string) => createHash("sha256").update(text).digest("hex");
  const STATUS = { id: "a1", file: sha(sha("PK")), keptSeconds: 80_000, state: "RUNNING", questions: 8, asked: 3, ahead: 0, secondsLeft: 200, failure: null };
  const posts = (api: FakeApi) => api.sent.filter((sent) => sent.path === "/api/analyses").length;
  const google = { ...MEMBER, modelProvider: "Google", draftAnalysis: true };
  const agree = async (page: Page) => {
    await page.getByRole("button", { name: "AI 분석하기" }).click();
    await page.getByLabel(/개인정보가 없음을 확인/).check();
    await expect(page.getByRole("button", { name: "동의하고 분석하기" })).toBeDisabled();
    await page.getByLabel(/국외로 전송하는 데 동의합니다/).check();
    await page.getByRole("button", { name: "동의하고 분석하기" }).click();
  };

  test("동의해야 보내고, 답이 모이면 결과를 보인 뒤 지운다", async ({ page, api }) => {
    let status: object = STATUS;
    let result: object = { id: "a1" };
    api.session(google).on("GET /api/analyses", () => ({ analysis: null })).on("DELETE /api/analyses/a1", () => undefined);
    api.on("POST /api/uploads", () => CODE_RESULT).on("POST /api/analyses", () => result).on("GET /api/analyses/a1", () => status);
    await open(page);
    await page.getByRole("button", { name: "AI 분석하기" }).click();
    await expect(page.getByText("AI 분석을 시작하면 파일 내용의 일부가 Google로 전송됩니다.")).toBeVisible();
    await expect(page.getByRole("dialog").getByText("AI 분석은 한 시간 넘게 걸릴 수 있습니다.")).toBeVisible();
    await expect(page.getByRole("button", { name: "동의하고 분석하기" })).toBeDisabled();
    await page.getByRole("button", { name: "취소" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(posts(api)).toBe(0);
    await agree(page);
    await expect(page.getByText(/질문 8개 중 3개 완료.*화면을 닫아도 계속되고/)).toBeVisible();
    status = { ...STATUS, state: "ANSWERED" };
    result = { result: RESULT };
    await expect(page.getByText("AI 분석 포함")).toBeVisible();
    await expect(page.getByRole("button", { name: /분석/ })).toHaveCount(0);
    expect(posts(api)).toBe(2);
    await expect.poll(() => api.sent.at(-1)).toMatchObject({ method: "DELETE", path: "/api/analyses/a1" });
  });

  test("서버에 닿지 않는 동안에도 멈추지 않고, 닿으면 이어서 보인다", async ({ page, api }) => {
    test.setTimeout(20_000);
    let status: unknown = STATUS;
    api.session(google).on("GET /api/analyses", () => ({ analysis: null })).on("GET /api/analyses/a1", () => status);
    api.on("POST /api/uploads", () => CODE_RESULT).on("POST /api/analyses", () => ({ id: "a1" }));
    await open(page);
    await agree(page);
    await expect(page.getByText(/8개 중 3개 완료/)).toBeVisible();
    status = problem(502, "닿지 않음");
    await page.waitForResponse((response) => response.status() === 502);
    await expect(page.getByText(/8개 중 3개 완료/)).toBeVisible();
    status = { ...STATUS, asked: 5 };
    await expect(page.getByText(/8개 중 5개 완료/)).toBeVisible();
    expect(posts(api)).toBe(1);
  });

  test("탭이 닫혀도 같은 파일을 다시 올리면 묻지 않고 이어진다", async ({ page, api }) => {
    const done = { ...STATUS, state: "ANSWERED", keptSeconds: 3000 };
    api.session(google).on("GET /api/analyses", () => ({ analysis: done })).on("GET /api/analyses/a1", () => done);
    api.on("POST /api/uploads", () => CODE_RESULT).on("POST /api/analyses", () => ({ result: RESULT })).on("DELETE /api/analyses/a1", () => undefined);
    await page.goto("/");
    await expect(page.getByText(/분석이 끝났습니다.*서버에 보관하지 않습니다.*같은 파일을 다시 올려 주세요.*50분 뒤 삭제/)).toBeVisible();
    await open(page);
    await expect(page.getByText("AI 분석 포함")).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("다른 화면에 다녀와도 이어 보고, 그만두면 지운다", async ({ page, api }) => {
    let analysis: object | null = null;
    api.session(google).on("GET /api/analyses", () => ({ analysis })).on("GET /api/analyses/a1", () => STATUS);
    api.on("POST /api/uploads", () => CODE_RESULT).on("POST /api/analyses", () => ({ id: "a1" }));
    api.on("DELETE /api/analyses/a1", () => {
      analysis = null;
    });
    await open(page);
    await agree(page);
    await expect(page.getByText(/8개 중 3개 완료/)).toBeVisible();
    analysis = STATUS;
    await page.getByRole("link", { name: "새 검증" }).first().click();
    await page.getByRole("link", { name: "이어 보기" }).click();
    await expect(page.getByText(/8개 중 3개 완료/)).toBeVisible();
    await page.getByRole("button", { name: "분석 그만두기" }).click();
    await expect(page.getByRole("button", { name: "AI 분석하기" })).toBeVisible();
    expect(api.sent.at(-1)).toMatchObject({ method: "DELETE", path: "/api/analyses/a1" });
  });

  test("다른 파일을 분석하고 있으면 알리고, 동의하면 바꾼다", async ({ page, api }) => {
    api.session(google).on("GET /api/analyses", () => ({ analysis: { ...STATUS, id: "b1", file: "x" } })).on("GET /api/analyses/a1", () => STATUS);
    api.on("POST /api/uploads", () => CODE_RESULT).on("POST /api/analyses", () => ({ id: "a1" })).on("DELETE /api/analyses/b1", () => undefined);
    await open(page);
    await expect(page.getByRole("button", { name: "분석 그만두기" })).toHaveCount(0);
    await page.getByRole("button", { name: "AI 분석하기" }).click();
    await expect(page.getByText(/다른 파일의 분석은 중단하고 삭제합니다/)).toBeVisible();
    await page.getByRole("button", { name: "취소" }).click();
    await agree(page);
    await expect(page.getByText(/8개 중 3개 완료/)).toBeVisible();
    expect(api.sent.slice(-2).map((sent) => sent.path)).toEqual(["/api/analyses/b1", "/api/analyses"]);
  });

  test("끝내지 못하면 이유를 보이고 이어서 한다", async ({ page, api }) => {
    let status: object = { ...STATUS, state: "FAILED", failure: "AI 서버가 붐빕니다." };
    api.session(google).on("GET /api/analyses", () => ({ analysis: null })).on("GET /api/analyses/a1", () => status);
    api.on("POST /api/uploads", () => CODE_RESULT).on("POST /api/analyses", () => ({ id: "a1" })).on("POST /api/analyses/a1/again", () => undefined);
    await open(page);
    await agree(page);
    await expect(page.getByText("AI 서버가 붐빕니다.")).toBeVisible();
    status = STATUS;
    await page.getByRole("button", { name: "AI 분석 다시 실행" }).click();
    await expect(page.getByText(/8개 중 3개 완료/)).toBeVisible();
    expect(posts(api)).toBe(1);
  });

  test("로그인해야 할 수 있고 결과가 사라진다고 알린다", async ({ page, api }) => {
    api.session({ ...ANONYMOUS, modelProvider: "Google", draftAnalysis: true });
    api.on("POST /api/uploads", () => UNMATCHED_RESULT);
    await page.goto("/");
    await page.getByRole("button", { name: "공시 전 파일" }).click();
    await expect(page.getByText(/결과 화면에서 따로 동의할 때만/)).toBeVisible();
    await expect(page.getByRole("complementary", { name: "AI 분석 안내" })).toBeVisible();
    await open(page);
    await page.getByRole("button", { name: "로그인하고 AI 분석 받기" }).click();
    await expect(page.getByText(/로그인한 뒤 파일을 다시 올려 주세요/)).toBeVisible();
  });
});
