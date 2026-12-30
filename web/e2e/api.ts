import { type Page, type Request, test as base } from "@playwright/test";
import type { Session, Verification } from "../src/lib/api";
import sample from "../src/lib/sample.json" with { type: "json" };

export { expect } from "@playwright/test";

const USAGE = { limit: 50, left: 48, resetsAt: "2026-12-29T15:00:00Z" };

export const ANONYMOUS: Session = {
  account: null,
  operator: false,
  logins: null,
  providers: ["NAVER", "KAKAO", "GOOGLE"],
  pending: null,
  modelReady: true,
  modelProvider: null,
  draftAnalysis: false,
  appsOpen: true,
  serverLocation: "호주 시드니",
  notices: [],
  reports: ["ANNUAL", "HALF", "Q1", "Q3"],
  code: USAGE,
  model: null,
};

export const MEMBER: Session = {
  ...ANONYMOUS,
  account: "1a2b3c4d",
  logins: [{ provider: "NAVER", createdAt: "2026-12-01T00:00:00Z" }],
  model: { ...USAGE, limit: 10, left: 9 },
};

export function verification(changes: Partial<Verification> = {}): Verification {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    company: "예시전자",
    title: "2025 사업보고서",
    year: 2025,
    report: "ANNUAL",
    rceptNo: "20260318000001",
    withModel: false,
    stage: "CODE",
    state: "DONE",
    step: null,
    failure: null,
    modelFailure: null,
    issues: 7,
    errors: 2,
    unverifiable: 36,
    model: null,
    newYear: null,
    modelQuestions: null,
    modelAsked: null,
    ahead: null,
    secondsLeft: null,
    createdAt: "2026-12-29T01:00:00Z",
    ...changes,
  };
}

type Answer = (request: Request) => unknown;

/** 답을 적지 않은 API를 부르면 404를 준다. */
export class FakeApi {
  /** 방문을 알린 것. 화면마다 보내므로 sent와 나눠 둔다. */
  readonly visits: unknown[] = [];
  /** 화면 안에서 쓴 기능을 알린 것. */
  readonly uses: string[] = [];
  readonly sent: { method: string; path: string; body: unknown; csrf: string | null }[] = [];
  private readonly answers = new Map<string, Answer>();

  on(route: string, answer: Answer): this {
    this.answers.set(route, answer);
    return this;
  }

  session(session: Session): this {
    return this.on("GET /api/session", () => session);
  }

  async attach(page: Page) {
    await page.route("**/api/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path === "/api/visits") {
        this.visits.push(request.postDataJSON());
        return route.fulfill({ status: 204 });
      }
      if (path === "/api/uses") {
        this.uses.push(request.postDataJSON().use);
        return route.fulfill({ status: 204 });
      }
      if (request.method() !== "GET") {
        const json = request.headers()["content-type"]?.startsWith("application/json");
        this.sent.push({
          method: request.method(),
          path,
          body: json ? request.postDataJSON() : null,
          csrf: await request.headerValue("x-xsrf-token"),
        });
      }
      const answer = this.answers.get(`${request.method()} ${path}`);
      const made = answer ? await answer(request) : problem(404, "찾을 수 없습니다.");
      const { status = 200, body } = made instanceof Problem ? made : { body: made };
      await route.fulfill({
        status,
        contentType: status < 400 ? "application/json" : "application/problem+json",
        body: body === undefined ? "" : JSON.stringify(body),
      });
    });
  }
}

class Problem {
  constructor(
    readonly status: number,
    readonly body: { detail: string },
  ) {}
}

export const problem = (status: number, detail: string) => new Problem(status, { detail });

export const RESULT = sample;
/** AI 분석을 하지 않은 결과. */
export const CODE_RESULT = { ...sample, model: null };

/** 코드가 감사보고서에서 짝을 찾지 못한 계정과목이 있는 결과. */
export const UNMATCHED_RESULT = {
  ...CODE_RESULT,
  unverifiable: [
    { rule: "audited-statement-amount", reason: "감사보고서에서 같은 항목을 찾지 못함", count: 5, items: ["무형자산", "대여금", "보증금", "선급금", "미수금"] },
    ...sample.unverifiable,
  ],
};

/** 화면에 오류가 나거나 옆으로 넘치면 실패한다. */
export const test = base.extend<{ api: FakeApi }>({
  api: [
    async ({ page, context }, use) => {
      await context.addCookies([{ name: "XSRF-TOKEN", value: "csrf-token", url: "http://localhost:3100" }]);
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      page.on("console", (message) => {
        // 서버가 거절한 요청은 브라우저가 따로 적는다.
        if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) errors.push(message.text());
      });
      const api = new FakeApi().session(ANONYMOUS).on("GET /api/account/apps", () => []);
      await api.attach(page);
      await use(api);
      const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      base.expect(over, "옆으로 넘침").toBeLessThanOrEqual(0);
      base.expect(errors).toEqual([]);
    },
    { auto: true },
  ],
});
