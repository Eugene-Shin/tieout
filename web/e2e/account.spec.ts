import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { ANONYMOUS, expect, MEMBER, problem, RESULT, test, verification } from "./api";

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
  await expect(page.getByRole("button", { name: "새 계정 만들기" })).toBeDisabled();
  await page.getByLabel(/만 18세 이상이며, 이용약관에 동의합니다/).check();
  await page.getByRole("button", { name: "새 계정 만들기" }).click();
  await expect(page).toHaveURL(/\/list/);
});

for (const next of ["https://example.com", "//example.com", "/\\example.com", "/\t/example.com", "/\n/example.com"]) {
  test(`로그인한 뒤 다른 사이트로 보내지 않는다: ${JSON.stringify(next)}`, async ({ page, api }) => {
    api.session(MEMBER).on("GET /api/verifications", () => ({ items: [], total: 0, size: 20 }));
    await page.goto(`/login?next=${encodeURIComponent(next)}`);
    await expect(page).toHaveURL("http://localhost:3100/");
  });
}

test("공지마다 배너를 띄우고, 일반 공지만 따로 닫을 수 있다", async ({ page, api }) => {
  const notices = [
    { id: 1, title: "<b>이용약관</b>이 바뀝니다.", body: "바뀌는 내용: 제11조", link: "/terms", closable: false },
    { id: 2, title: "새 기능", body: "일치한 비교도 볼 수 있습니다.", link: null, closable: true },
    { id: 3, title: "점검 안내", body: "1월 3일 새벽에 멈춥니다.", link: null, closable: true },
  ];
  api.session({ ...ANONYMOUS, notices }).on("GET /api/notices", () => [
    { id: 3, kind: "GENERAL", title: "점검 안내", body: "첫 줄\n둘째 줄", link: null, shownFrom: "2026-12-30T00:00:00Z" },
  ]);
  await page.goto("/rules");
  const shown = page.getByRole("region", { name: "알림" });
  await expect(shown.getByRole("paragraph")).toHaveCount(3);
  await expect(shown).toContainText("<b>이용약관</b>이 바뀝니다.");
  await expect(shown).not.toContainText("제11조");
  await expect(shown.getByRole("button")).toHaveCount(2);
  await shown.getByRole("button", { name: "새 기능 닫기" }).click();
  await expect(shown).toContainText("점검 안내");
  await expect(shown).not.toContainText("새 기능");
  await page.reload();
  await expect(shown).toContainText("점검 안내");
  await expect(shown).not.toContainText("새 기능");
  await shown.getByRole("link", { name: "자세히 보기" }).first().click();
  await expect(page).toHaveURL(/\/notices/);
  await expect(shown).toBeVisible();
  await expect(page.getByRole("article")).toContainText("둘째 줄");
});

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

test("앱을 연결할지 물을 때 앱의 주소와 돌아갈 곳을 보인다", async ({ page, api }) => {
  // 옮겨 간 뒤의 요청은 page.route가 가로채지 못해 앱 대신 받을 서버를 띄운다.
  const client = createServer((_, answer) => answer.setHeader("Content-Type", "text/html; charset=utf-8").end("<p>돌아옴")).listen(0, "localhost");
  let sent = "";
  await page.route("**/oauth2/authorize", (route) => {
    sent = route.request().postData() ?? "";
    return route.fulfill({ status: 302, headers: { Location: `http://localhost:${(client.address() as AddressInfo).port}/callback?code=x` } });
  });
  const app = { clientId: "https://app.example.com/a.json", name: "예시 앱", appHost: "app.example.com" };
  api.session(MEMBER).on("GET /api/connect", (request) => {
    expect(new URL(request.url()).searchParams.get("state")).toBe("a+b=");
    return { ...app, redirectHost: "localhost", local: true, scopes: ["read", "verify"] };
  });
  const response = await page.goto("/connect?client_id=x&scope=verify&state=a%2Bb%3D");
  // 다른 사이트가 이 화면을 끼워 넣고 누르게 할 수 없다.
  expect(response?.headers()["content-security-policy"]).toContain("frame-ancestors 'none'");
  await expect(page.getByText("외부 AI 서비스 app.example.com에서 내 계정에")).toBeVisible();
  await expect(page.getByText("이 컴퓨터 (localhost)")).toBeVisible();
  await expect(page.getByText("다른 프로그램이 이 서비스인 척할 수 있습니다.")).toBeVisible();
  await page.getByRole("checkbox", { name: /검증 실행/ }).uncheck();
  // 동의하지 않으면 보내지 않는다.
  await page.getByRole("button", { name: "동의하고 연결" }).click();
  expect(sent).toBe("");
  await page.getByRole("checkbox", { name: /국외 이전에 동의/ }).check();
  await page.getByRole("button", { name: "동의하고 연결" }).click();
  await expect(page.getByText("돌아옴")).toBeVisible();
  expect([...new URLSearchParams(sent)]).toEqual([
    ["client_id", app.clientId],
    ["state", "a+b="],
    ["scope", "read"],
  ]);
  client.close();
});

test("앱 연결을 취소하면 권한 없이 답한다", async ({ page, api }) => {
  let sent = "";
  await page.route("**/oauth2/authorize", (route) => {
    sent = route.request().postData() ?? "";
    return route.fulfill({ contentType: "text/html; charset=utf-8", body: "<p>취소됨" });
  });
  api.session(MEMBER).on("GET /api/connect", () => ({ clientId: "https://a.example/x", name: "앱", appHost: "a.example", redirectHost: "b.example", local: false, scopes: ["read", "verify"] }));
  await page.goto("/connect?state=s");
  await expect(page.getByText("다른 사이트인 b.example로 연결 권한이 넘어갑니다.")).toBeVisible();
  await page.getByRole("button", { name: "취소" }).click();
  await expect(page.getByText("취소됨")).toBeVisible();
  expect(new URLSearchParams(sent).has("scope")).toBe(false);
});

test("연결할 수 없는 앱이면 이유를 보인다", async ({ page }) => {
  await page.goto("/connect?error=app");
  await expect(page.getByText("외부 AI 서비스의 정보를 확인할 수 없어 연결하지 않았습니다.")).toBeVisible();
  await expect(page.getByRole("button")).toHaveCount(0);
});

test("앱을 연결하러 와서 로그인하면 연결로 돌아간다", async ({ page, api }) => {
  await page.route("**/oauth2/authorize?**", (route) => route.fulfill({ contentType: "text/html; charset=utf-8", body: "<p>이어서 연결" }));
  await page.goto("/login?next=%2Foauth2%2Fauthorize%3Fclient_id%3Dx");
  await expect(page.getByText("외부 AI 서비스를 연결하려면 로그인이 필요합니다.")).toBeVisible();
  api.session(MEMBER);
  await page.reload();
  await expect(page.getByText("이어서 연결")).toBeVisible();
});

test("계정에서 연결된 앱을 해제한다", async ({ page, api }) => {
  const app = { id: "https://app.example.com/a.json", name: "예시 앱", host: "app.example.com", connectedAt: "2026-12-29T00:00:00Z", scopes: ["read", "draft"] };
  api
    .session(MEMBER)
    .on("GET /api/account/apps", () => [app])
    .on("DELETE /api/account/apps", (request) => {
      expect(new URL(request.url()).searchParams.get("id")).toBe(app.id);
      api.on("GET /api/account/apps", () => []);
    });
  await page.goto("/account");
  await expect(page.getByText("http://localhost:3100/mcp")).toBeVisible();
  await expect(page.getByText("허용한 일: 결과 보기, 공시 전 파일 검증")).toBeVisible();
  await page.getByRole("button", { name: "app.example.com 연결 해제" }).click();
  await expect(page.getByText("예시 앱")).toHaveCount(0);
  await expect(page.getByText("아직 없습니다.")).toBeVisible();
});

test("외부 AI에 넣을 서버 주소를 복사하고, 막히면 알린다", async ({ page, api }) => {
  api.session(MEMBER);
  await page.addInitScript(() => {
    const written: string[] = [];
    Object.assign(window, { written, blocked: false });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async (text: string) => ((window as unknown as { blocked: boolean }).blocked ? Promise.reject(new Error()) : void written.push(text)) },
    });
  });
  await page.goto("/account");
  await page.getByRole("button", { name: "복사", exact: true }).click();
  await expect(page.getByRole("button", { name: "복사됨" })).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { written: string[] }).written)).toEqual(["http://localhost:3100/mcp"]);
  await page.evaluate(() => Object.assign(window, { blocked: true }));
  await page.getByRole("button", { name: "복사됨" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "복사하지 못했습니다." })).toBeVisible();
  await expect(page.getByRole("link", { name: "연결 방법 보기" })).toHaveAttribute("href", "/external-ai");
});

const DRAFT = "22222222-2222-4222-8222-222222222222";

for (const detailed of [false, true]) {
  test(`외부 AI 서비스가 준 링크로 파일을 올린다: 자세한 결과 ${detailed ? "보냄" : "보내지 않음"}`, async ({ page, api }) => {
    let asked = "";
    api
      .session(MEMBER)
      .on(`GET /api/drafts/${DRAFT}`, () => ({ app: "https://ai.example.com/a.json", appHost: "ai.example.com", appName: "예시 AI" }))
      .on(`POST /api/drafts/${DRAFT}`, (request) => {
        asked = new URL(request.url()).search;
        return RESULT;
      });
    await page.goto(`/file/${DRAFT}`);
    await expect(page.getByText("외부 AI 서비스 ai.example.com(예시 AI)에서 요청한 검증입니다.")).toBeVisible();
    const box = page.getByRole("checkbox", { name: /자세한 결과도/ });
    // 미공개 정보라 직접 켜야 한다.
    await expect(box).not.toBeChecked();
    await expect(page.getByText("ai.example.com의 제공자에게 넘어갑니다.")).toBeVisible();
    if (detailed) await box.check();
    await page.locator("input[type=file]").setInputFiles({ name: "xbrl.zip", mimeType: "application/zip", buffer: Buffer.from("PK") });
  await page.getByLabel(/위 내용을 확인했습니다/).check();
    // 보내는 동안 바꾸면 앱이 받은 것과 화면의 설명이 달라진다.
    await page.route(`**/api/drafts/${DRAFT}?**`, async (route) => {
      await expect(box).toBeDisabled();
      await route.fallback();
    });
    await page.getByRole("button", { name: "검증하기" }).click();
    await expect(page.getByText(detailed ? /금액과 근거를 포함한 결과를 볼 수/ : /지적사항의 종류를 볼 수/)).toBeVisible();
    expect(asked).toBe(`?detailed=${detailed}`);
  });
}

test("올리기 링크는 로그인한 뒤에 열리고, 이미 쓴 링크는 이유를 보인다", async ({ page, api }) => {
  await page.goto(`/file/${DRAFT}`);
  await expect(page).toHaveURL(new RegExp(`/login\\?next=.*${DRAFT}`));
  api.session(MEMBER).on(`GET /api/drafts/${DRAFT}`, () => problem(404, "이미 썼거나 시간이 지난 링크입니다."));
  await page.goto(`/file/${DRAFT}`);
  await expect(page.getByText("이미 썼거나 시간이 지난 링크입니다.")).toBeVisible();
  await expect(page.getByRole("button", { name: "검증하기" })).toHaveCount(0);
});

test("앱 연결을 열지 않았으면 계정 화면에 보이지 않는다", async ({ page, api }) => {
  api.session({ ...MEMBER, appsOpen: false }).on("GET /api/account/apps", () => []);
  await page.goto("/account");
  await expect(page.getByText("오늘 남은 이용량")).toBeVisible();
  await expect(page.getByRole("main").getByText("외부 AI 연결", { exact: true })).toHaveCount(0);
  await expect(page.getByText("/mcp")).toHaveCount(0);
});

test("로그인하면 머리글의 사람 아이콘으로 계정 화면을 연다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  await page.goto("/rules");
  await expect(page.getByRole("banner").getByRole("link", { name: "로그인" })).toHaveText("로그인");
  api.session(MEMBER);
  await page.goto("/rules");
  const link = page.getByRole("banner").getByRole("link", { name: "계정", exact: true });
  await expect(link).toHaveText("");
  const box = (await link.boundingBox())!;
  expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await link.click();
  await expect(page).toHaveURL(/\/account$/);
  await expect(link).toHaveAttribute("aria-current", "page");
});

test("심사용 로그인은 닫혀 있으면 없는 화면이고, 열려 있으면 비밀번호로 들어간다", async ({ page, api }) => {
  api.session(ANONYMOUS).on("GET /api/review", () => problem(404, "화면을 찾을 수 없습니다."));
  await page.goto("/login/review");
  await expect(page.getByText("화면을 찾을 수 없습니다.")).toBeVisible();
  await expect(page.getByLabel("Password")).toHaveCount(0);

  api
    .on("GET /api/review", () => undefined)
    .on("POST /api/review", (request) => {
      if (request.postDataJSON().password !== "right") return problem(401, "The password is not correct.");
      api.session({ ...MEMBER, logins: [] });
    })
    .on("GET /api/verifications", () => ({ items: [], total: 0, size: 20 }));
  await page.reload();
  await page.getByLabel("Password").fill("wrong");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "not correct" })).toBeVisible();
  await page.getByLabel("Password").fill("right");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/list/);
});
