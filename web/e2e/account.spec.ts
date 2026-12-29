import { ANONYMOUS, expect, MEMBER, problem, test, verification } from "./api";

test("처음 보는 로그인은 새 계정을 만들지 먼저 묻는다", async ({ page, api }) => {
  api
    .session({ ...ANONYMOUS, pending: "KAKAO" })
    .on("POST /api/account", () => {
      api.session(MEMBER);
    })
    .on("GET /api/verifications", () => ({ items: [], total: 0, size: 20 }));
  await page.goto("/login?next=/list");
  await expect(page.getByText("이 카카오 계정으로 만든 Tieout 계정이 없습니다.")).toBeVisible();
  await expect(page.getByRole("link", { name: /네이버/ })).toHaveAttribute("href", /connect/);
  await expect(page.getByRole("link", { name: /카카오/ })).toHaveCount(0);
  await page.getByRole("button", { name: "새 계정 만들기" }).click();
  await expect(page).toHaveURL(/\/list/);
});

for (const next of ["https://example.com", "//example.com", "/\\example.com"]) {
  test(`로그인한 뒤 다른 사이트로 보내지 않는다: ${next}`, async ({ page, api }) => {
    api.session(MEMBER).on("GET /api/verifications", () => ({ items: [], total: 0, size: 20 }));
    await page.goto(`/login?next=${encodeURIComponent(next)}`);
    await expect(page).toHaveURL("http://localhost:3100/");
  });
}

test("로그인하지 않으면 목록과 계정은 로그인 화면으로 보낸다", async ({ page }) => {
  await page.goto("/list");
  await expect(page).toHaveURL(/\/login\?next=\/list/);
  await page.goto("/account");
  await expect(page).toHaveURL(/\/login\?next=\/account/);
});

test("목록에서 상태로 고르고 검색한다", async ({ page, api }) => {
  const asked: string[] = [];
  const all = [
    verification(),
    verification({ id: "2", company: "예시화학", state: "RUNNING", step: "FETCH", issues: null, errors: null, unverifiable: null }),
    verification({ id: "3", company: "예시중공업", state: "FAILED", failure: "XBRL 파일이 없는 공시입니다.", issues: null }),
  ];
  api.session(MEMBER).on("GET /api/verifications", (request) => {
    const query = new URL(request.url()).searchParams;
    asked.push(query.toString());
    const items = all.filter((item) => (!query.get("status") || item.state === query.get("status")) && item.company!.includes(query.get("q") ?? ""));
    return { items, total: items.length, size: 20 };
  });
  await page.goto("/list");
  await expect(page.getByText("예시중공업")).toBeVisible();
  await expect(page.getByText("XBRL 파일이 없는 공시입니다.")).toBeVisible();
  await page.getByRole("button", { name: "완료" }).click();
  await expect(page.getByText("예시화학")).toHaveCount(0);
  await page.getByRole("button", { name: "전체" }).click();
  await page.getByRole("searchbox").fill("화학");
  await expect(page.getByText("예시전자")).toHaveCount(0);
  await expect(page.getByText("예시화학")).toBeVisible();
});

test("계정에서 로그인 방법을 해제하고, 하나 남으면 해제할 수 없다", async ({ page, api }) => {
  const two = [...MEMBER.logins!, { provider: "GOOGLE" as const, createdAt: "2026-12-02T00:00:00Z" }];
  api.session({ ...MEMBER, logins: two }).on("DELETE /api/account/logins/GOOGLE", () => {
    api.session(MEMBER);
    return { failed: ["GOOGLE"] };
  });
  await page.goto("/account");
  await page.getByRole("button", { name: "Google 해제" }).click();
  await expect(page.getByText(/Google 설정에서 직접 끊어 주세요/)).toBeVisible();
  await expect(page.getByRole("button", { name: /해제/ })).toHaveCount(0);
  await expect(page.getByText("48/50")).toBeVisible();
});

test("계정 삭제는 한 번 더 묻고, 실패하면 이유를 보인다", async ({ page, api }) => {
  api.session(MEMBER).on("DELETE /api/account", () => problem(500, "삭제하지 못했습니다."));
  await page.goto("/account");
  await page.getByRole("button", { name: "삭제", exact: true }).click();
  expect(api.sent).toEqual([]);
  await page.getByRole("button", { name: "계정 삭제" }).click();
  await expect(page.getByText("삭제하지 못했습니다.")).toBeVisible();
  expect(api.sent).toEqual([{ method: "DELETE", path: "/api/account", body: null, csrf: "csrf-token" }]);
});
