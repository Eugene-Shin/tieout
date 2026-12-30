import { expect, type FakeApi, MEMBER, problem, test } from "./api";

const OPERATOR = { ...MEMBER, operator: true };
const LOG = {
  items: [
    { at: "2026-12-30T09:20:00Z", operator: "1a2b3c4d", address: "203.0.113.7", action: "CODE_ENTERED", target: null, detail: null },
    { at: "2026-12-30T09:10:00Z", operator: null, address: null, action: "GRANT", target: "1a2b3c4d-0000-4000-8000-000000000000", detail: null },
  ],
  total: 2,
  size: 50,
};

function enter(api: FakeApi) {
  return api.session(OPERATOR).on("GET /api/admin", () => ({ entered: true })).on("GET /api/admin/log", () => LOG);
}

test("운영자가 아니면 운영 화면이 없는 것처럼 보인다", async ({ page, api }) => {
  api.session(MEMBER);
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "찾을 수 없는 화면입니다." })).toBeVisible();
  await page.goto("/account");
  await expect(page.getByText("1a2b3c4d")).toBeVisible();
  await expect(page.getByRole("link", { name: "운영 화면" })).toHaveCount(0);
});

test("운영자는 인증번호를 넣고 들어간다", async ({ page, api }) => {
  let entered = false;
  enter(api)
    .on("GET /api/admin", () => ({ entered }))
    .on("POST /api/admin/code", (request) => {
      if (request.postDataJSON().code !== "123456") return problem(400, "인증번호가 맞지 않습니다.");
      entered = true;
    });
  await page.goto("/account");
  await page.getByRole("link", { name: "운영 화면" }).click();
  await page.getByLabel("인증번호").fill("000000");
  await page.getByRole("button", { name: "들어가기" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "맞지 않습니다" })).toBeVisible();
  await page.getByLabel("인증번호").fill("123456");
  await page.getByRole("button", { name: "들어가기" }).click();
  await expect(page.getByRole("navigation", { name: "운영 화면" })).toBeVisible();
});

test("운영 기록은 한국 시각으로 보인다", async ({ page, api }) => {
  enter(api);
  await page.goto("/admin");
  const rows = page.getByRole("row");
  await expect(rows.nth(1)).toContainText("2026-12-30 18:20");
  await expect(rows.nth(1)).toContainText("운영 화면 들어감");
  await expect(rows.nth(2)).toContainText("운영자 지정");
  await expect(rows.nth(2)).toContainText("서버");
});

test("오래 쓰지 않아 막히면 인증번호를 다시 묻는다", async ({ page, api }) => {
  let entered = true;
  enter(api)
    .on("GET /api/admin", () => ({ entered }))
    .on("GET /api/admin/log", () => {
      entered = false;
      return problem(403, "");
    });
  await page.goto("/admin");
  await expect(page.getByLabel("인증번호")).toBeVisible();
});
