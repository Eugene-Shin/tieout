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

const DAYS = ["2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30"];
const USES = {
  days: DAYS.map((day, index) => ({ day, counts: index % 2 ? {} : { VERIFY: 10 + index, VERIFY_DONE: 9, EXCEL: 2, AI_DONE: 1, AI_FAILED: 1 } })),
  funnel: { visitors: 40, verified: 20, signedIn: 5, analyzed: 1 },
  modelSeconds: 4320,
};
const ACCOUNT = {
  id: "1a2b3c4d-0000-4000-8000-000000000000",
  number: "1a2b3c4d",
  createdAt: "2026-12-30T01:00:00Z",
  lastAt: "2026-12-30T09:00:00Z",
  verifications: 12,
  analyses: 3,
  files: 2,
  downloads: 4,
  views: 7,
  limits: 1,
  suspendedUntil: null as string | null,
};
const VISITS = {
  visitors: 41,
  views: 1230,
  days: DAYS.map((day, index) => ({ day, visitors: index * 3, views: index * 20 })),
  screens: [
    { name: "/", count: 800 },
    { name: "/filings", count: 430 },
  ],
  landings: [{ name: "/", count: 41 }],
  referrers: [{ name: "search.naver.com", count: 12 }],
  promotions: [{ name: "blog / post", count: 3 }],
  devices: [
    { name: "PC", count: 30 },
    { name: "휴대폰", count: 11 },
  ],
  countries: [{ name: "KR", count: 40 }],
};

function enter(api: FakeApi) {
  return api
    .session(OPERATOR)
    .on("GET /api/admin", () => ({ entered: true }))
    .on("GET /api/admin/log", () => LOG)
    .on("GET /api/admin/visits", () => VISITS)
    .on("GET /api/admin/uses", () => USES)
    .on("GET /api/admin/accounts", () => ({ items: [ACCOUNT], total: 1, size: 50 }));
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
  await page.goto("/admin/log");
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
  await page.goto("/admin/log");
  await expect(page.getByLabel("인증번호")).toBeVisible();
});

test("통계는 기간을 골라 보고, 날마다의 수를 표로도 읽는다", async ({ page, api }) => {
  const asked: (string | null)[] = [];
  enter(api).on("GET /api/admin/visits", (request) => {
    asked.push(new URL(request.url()).searchParams.get("days"));
    return VISITS;
  });
  await page.goto("/admin");
  await expect(page.getByText("1,230")).toBeVisible();
  await expect(page.getByText("search.naver.com")).toBeVisible();
  await expect(page.getByText("대한민국")).toBeVisible();
  await expect(page.getByText("공시별 결과")).toBeVisible();
  await page.getByRole("button", { name: "30일" }).click();
  await expect.poll(() => asked).toEqual(["7", "30"]);
  await page.getByText("표로 보기").first().click();
  await expect(page.getByRole("row", { name: "12-30 18 120" })).toBeVisible();
});

test("접속 IP는 따로 열 때만 읽는다", async ({ page, api }) => {
  let read = 0;
  enter(api).on("GET /api/admin/addresses", () => {
    read += 1;
    return { items: [{ address: "203.0.113.1", views: 4, browsers: 2, accounts: "1a2b3c4d", first: "2026-12-30T01:00:00Z", last: "2026-12-30T02:00:00Z" }], total: 1, size: 50 };
  });
  await page.goto("/admin");
  await expect(page.getByText("1,230")).toBeVisible();
  expect(read).toBe(0);
  await page.getByRole("link", { name: "접속 IP" }).click();
  await expect(page.getByRole("row", { name: /203\.0\.113\.1/ })).toContainText("1a2b3c4d");
});

test("화면을 옮길 때마다 방문을 알리고, 들어온 곳은 처음 한 번만 적는다", async ({ page, api }) => {
  await page.goto("/rules?utm_source=blog&utm_campaign=open&q=secret", { referer: "https://search.example.com/?q=secret" });
  await expect.poll(() => api.visits).toEqual([{ path: "/rules", referrer: "https://search.example.com", source: "blog", campaign: "open" }]);
  await page.getByRole("link", { name: "이용약관" }).click();
  await expect.poll(() => api.visits.slice(1)).toEqual([{ path: "/terms" }]);
});

test("기능마다 쓴 수와 방문이 어디까지 이어졌는지 본다", async ({ page, api }) => {
  enter(api);
  await page.goto("/admin/uses");
  await expect(page.getByRole("listitem").filter({ hasText: "공시 조회 검증" })).toContainText("52");
  await expect(page.getByRole("listitem").filter({ hasText: "검증을 맡김" })).toContainText("20명, 50%");
  await expect(page.getByText("1시간 12분")).toBeVisible();
  await page.getByText("날짜별 표").click();
  await expect(page.getByRole("row", { name: /^12-30/ })).toContainText("16");
});

test("계정은 번호로 찾는다", async ({ page, api }) => {
  const asked: string[] = [];
  enter(api).on("GET /api/admin/accounts", (request) => {
    asked.push(new URL(request.url()).searchParams.get("number") ?? "");
    return { items: [ACCOUNT], total: 1, size: 50 };
  });
  await page.goto("/admin/accounts");
  await expect(page.getByRole("row", { name: /1a2b3c4d/ })).toContainText("2026-12-30");
  await page.getByRole("searchbox").fill("1A2B ");
  await expect.poll(() => asked.at(-1)).toBe("1a2b");
});

test("계정은 까닭을 적고 한 번 더 확인해야 정지한다", async ({ page, api }) => {
  let until: string | null = null;
  enter(api)
    .on("GET /api/admin/accounts", () => ({ items: [{ ...ACCOUNT, suspendedUntil: until }], total: 1, size: 50 }))
    .on(`POST /api/admin/accounts/${ACCOUNT.id}/suspend`, () => {
      until = "2027-01-06T09:00:00Z";
    })
    .on(`POST /api/admin/accounts/${ACCOUNT.id}/unsuspend`, () => {
      until = null;
    });
  await page.goto("/admin/accounts");
  await page.getByRole("button", { name: "1a2b3c4d 정지하기" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "7일 정지하기" })).toBeDisabled();
  await dialog.getByLabel(/사유/).fill("자동화 도구로 한도를 피함");
  await dialog.getByRole("button", { name: "7일 정지하기" }).click();
  await expect(page.getByText("2027-01-06 18:00까지")).toBeVisible();
  expect(api.sent.at(-1)?.body).toEqual({ days: 7, reason: "자동화 도구로 한도를 피함" });
  await page.getByRole("button", { name: "1a2b3c4d 정지 풀기" }).click();
  await dialog.getByRole("button", { name: "취소" }).click();
  await expect(page.getByText("2027-01-06 18:00까지")).toBeVisible();
  await page.getByRole("button", { name: "1a2b3c4d 정지 풀기" }).click();
  await dialog.getByRole("button", { name: "정지 풀기" }).click();
  await expect(page.getByRole("button", { name: "1a2b3c4d 정지하기" })).toBeVisible();
});

test("공지는 미리 보고 확인한 뒤에 올리고, 삭제할 수 있다", async ({ page, api }) => {
  const posted: Record<string, unknown>[] = [];
  enter(api)
    .on("GET /api/admin/notices", () => ({
      items: posted.map((notice) => ({ ...notice, id: 1, account: null, shownFrom: "2026-12-29T15:00:00Z", shownUntil: "2099-12-30T15:00:00Z", withdrawn: false })),
      total: posted.length,
      size: 50,
    }))
    .on("POST /api/admin/notices", (request) => {
      if (posted.length === 0 && request.postDataJSON().title === "안 됨") return problem(400, "끝나는 날을 확인해 주세요.");
      posted.push(request.postDataJSON());
    })
    .on("POST /api/admin/notices/1/banner", (request) => {
      posted[0] = { ...posted[0], ...request.postDataJSON() };
    })
    .on("POST /api/admin/notices/1/withdrawn", () => undefined);
  await page.goto("/admin/notices");
  await page.getByLabel("제목").fill("안 됨");
  await page.getByLabel("내용").fill("첫 줄\n둘째 줄");
  await page.getByLabel("링크").selectOption("이용약관");
  await page.getByLabel(/끝나는 날/).fill("2099-12-30");
  await expect(page.getByRole("link", { name: "자세히 보기" })).toHaveAttribute("href", "/notices");
  await page.getByRole("button", { name: "공지 올리기" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("모든 이용자에게");
  await dialog.getByRole("button", { name: "올리기" }).click();
  await expect(dialog.getByRole("alert")).toContainText("끝나는 날을 확인");
  await dialog.getByRole("button", { name: "취소" }).click();
  await page.getByLabel("제목").fill("점검 안내");
  await page.getByRole("button", { name: "공지 올리기" }).click();
  await dialog.getByRole("button", { name: "올리기" }).click();
  await expect(page.getByText(/올라가 있음, 일반, 배너, 모두에게/)).toBeVisible();
  expect(posted[0]).toMatchObject({ kind: "GENERAL", number: null, link: "/terms", until: "2099-12-30", banner: true });
  await page.getByRole("button", { name: "점검 안내 배너에서 내리기" }).click();
  await dialog.getByRole("button", { name: "배너에서 내리기" }).click();
  await expect(page.getByText(/일반, 공지사항 화면에만/)).toBeVisible();
  await expect(page.getByRole("button", { name: "점검 안내 배너로 띄우기" })).toBeVisible();
  await page.getByRole("button", { name: "점검 안내 공지 삭제" }).click();
  await dialog.getByRole("button", { name: "공지 삭제" }).click();
  await expect(dialog).toHaveCount(0);
  expect(api.sent.at(-1)?.body).toEqual({ withdrawn: true });
});

test("신고를 확인하고 마쳤다고 적는다", async ({ page, api }) => {
  let done = false;
  enter(api)
    .on("GET /api/admin/reports", (request) => {
      const items = new URL(request.url()).searchParams.get("done") === String(done)
        ? [{ id: 7, at: "2026-12-30T01:00:00Z", rceptNo: null, company: null, rule: "cal-sum", verdict: "오류", item: null, note: "<b>이상합니다</b>", done }]
        : [];
      return { items, total: items.length, size: 50 };
    })
    .on("POST /api/admin/reports/7/done", () => {
      done = true;
    });
  await page.goto("/admin/reports");
  await expect(page.getByRole("article")).toContainText("공시 전 파일");
  await expect(page.getByText("<b>이상합니다</b>")).toBeVisible();
  await page.getByRole("button", { name: "확인 마침" }).click();
  await expect(page.getByText("확인할 신고가 없습니다.")).toBeVisible();
  await page.getByRole("tab", { name: "확인한 것" }).or(page.getByRole("button", { name: "확인한 것" })).click();
  await expect(page.getByRole("button", { name: "다시 확인하기" })).toBeVisible();
});

test("실패한 작업을 이유별로 보고 다시 돌린다", async ({ page, api }) => {
  const failure = { id: "f1", at: "2026-12-30T01:00:00Z", account: "1a2b3c4d" as string | null, rceptNo: "20260318000001", company: "으라차차전자", title: "사업보고서 (2025.12)", year: null, report: null, ai: false, reason: "읽지 못했습니다." };
  let left = [failure, { ...failure, id: "f2", account: null, rceptNo: null, title: null, year: 2025, report: "ANNUAL", ai: true, reason: "끝내지 못했습니다." }];
  enter(api)
    .on("GET /api/admin/failures", (request) => {
      const reason = new URL(request.url()).searchParams.get("reason");
      const items = left.filter((row) => !reason || row.reason === reason);
      return { reasons: left.map((row) => ({ reason: row.reason, ai: row.ai, count: 1 })), items, total: items.length, size: 50 };
    })
    .on("POST /api/admin/failures/f1/retry", () => {
      left = left.slice(1);
    })
    .on("POST /api/admin/failures/f2/retry", () => problem(409, "한도에 닿아 다시 돌릴 수 없습니다."));
  await page.goto("/admin/failures");
  await expect(page.getByRole("cell", { name: "으라차차전자 2025 사업보고서", exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "1a2b3c4d" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "로그인 안 함" })).toBeVisible();
  await page.getByLabel("실패한 이유").selectOption("읽지 못했습니다.");
  await expect(page.getByRole("row")).toHaveCount(2);
  await page.getByLabel("실패한 이유").selectOption("");
  await page.getByRole("button", { name: /2025\.12.* 다시 돌리기/ }).click();
  await expect(page.getByRole("row")).toHaveCount(2);
  await page.getByRole("button", { name: /다시 돌리기/ }).click();
  await expect(page.getByText("한도에 닿아 다시 돌릴 수 없습니다.")).toBeVisible();
});

test("AI 분석을 끄고 켜고 한도를 바꾼다", async ({ page, api }) => {
  let given: { modelOpen: boolean; modelDaily: number | null; accountModelDaily: number | null } = { modelOpen: true, modelDaily: null, accountModelDaily: null };
  enter(api)
    .on("GET /api/admin/settings", () => ({ ...given, defaultModelDaily: 50, defaultAccountModelDaily: 10, usedToday: 3, withinSpending: true }))
    .on("GET /api/admin/uses", () => ({ days: [{ day: "2026-12-30", counts: { DART_CALL: 1234, MODEL_SENT: 200, MODEL_REFUSED: 150 } }] }))
    .on("POST /api/admin/settings", (request) => {
      given = request.postDataJSON();
    });
  await page.goto("/admin/settings");
  await expect(page.getByRole("row", { name: /1,234 200 150 75%/ })).toBeVisible();
  await page.getByRole("button", { name: "끄기" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "끄기" }).click();
  await expect(page.getByText("AI 분석 꺼짐")).toBeVisible();
  expect(api.sent.at(-1)?.body).toEqual({ modelOpen: false, modelDaily: null, accountModelDaily: null });
  await page.getByLabel("하루 전체 한도").fill("30");
  await page.getByRole("button", { name: "한도 바꾸기" }).click();
  await expect(dialog).toContainText("전체 30건, 계정마다 10건");
  await dialog.getByRole("button", { name: "바꾸기" }).click();
  await expect(page.getByText("하루 한도 30건")).toBeVisible();
  expect(api.sent.at(-1)?.body).toEqual({ modelOpen: false, modelDaily: 30, accountModelDaily: null });
});
