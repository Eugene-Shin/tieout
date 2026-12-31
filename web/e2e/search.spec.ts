import { expect, test } from "./api";
import { ANONYMOUS } from "./api";

const SITE = "https://tieout.kr";
const PUBLIC = ["/", "/example", "/rules", "/external-ai", "/terms", "/privacy"];
const PRIVATE = ["/list", "/login", "/account", "/connect", "/file", "/file/x", "/results/x", "/filings/20260310002820"];

test("검색 로봇에 사이트맵을 알리고, 사이트맵에는 누구나 볼 화면만 적는다", async ({ request }) => {
  expect(await (await request.get("/robots.txt")).text()).toContain(`Sitemap: ${SITE}/sitemap.xml`);
  const map = await (await request.get("/sitemap.xml")).text();
  expect([...map.matchAll(/<loc>(.+?)<\/loc>/g)].map((found) => found[1])).toEqual(PUBLIC.map((path) => SITE + (path === "/" ? "" : path)));
});

test("첫 화면의 head에 검색 등록의 소유 확인 값이 있다", async ({ request }) => {
  const [head] = (await (await request.get("/")).text()).split("</head>");
  expect(head).toMatch(/<meta name="google-site-verification" content="[\w-]{43}"/);
  expect(head).toMatch(/<meta name="naver-site-verification" content="[0-9a-f]{40}"/);
});

test("첫 화면에만 검색용 사이트 정보가 있고, 다른 이름은 화면과 제목에 나오지 않는다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  await page.goto("/");
  const site = page.locator('script[type="application/ld+json"]');
  expect(JSON.parse((await site.textContent())!)).toEqual({
    "@context": "https://schema.org",
    "@type": "WebSite",
    name: "Tieout",
    alternateName: ["타이아웃", "Tie out", "tieout.kr"],
    url: `${SITE}/`,
  });
  await expect(page.locator("body")).not.toContainText("타이아웃", { useInnerText: true });
  expect(await page.title()).not.toContain("타이아웃");
  await page.goto("/rules");
  await expect(site).toHaveCount(0);
});

test("누구나 볼 화면마다 제목과 설명이 다르고 대표 주소가 있다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  const seen = new Set<string>();
  for (const path of PUBLIC) {
    await page.goto(path);
    seen.add(await page.title());
    seen.add((await page.locator('meta[name="description"]').getAttribute("content"))!);
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", SITE + (path === "/" ? "" : path));
    await expect(page.locator('meta[name="robots"]')).toHaveCount(0);
  }
  expect(seen.size).toBe(PUBLIC.length * 2);
});

test("이용자마다 다른 화면은 검색에 나오지 않게 한다", async ({ request }) => {
  for (const path of PRIVATE) {
    const html = await (await request.get(path)).text();
    expect(html, path).toMatch(/<meta name="robots" content="noindex/);
    expect(html, path).toMatch(/<title>.+ \| Tieout<\/title>/);
    expect(html, path).not.toContain('rel="canonical"');
  }
});

test("외부 AI 연결 안내는 로그인하지 않아도 보이고, 연결 주소와 영어 설명이 있다", async ({ page, api }) => {
  api.session(ANONYMOUS);
  await page.goto("/rules");
  await page.getByRole("contentinfo").getByRole("link", { name: "외부 AI 연결" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("외부 AI 연결");
  await expect(page.locator("code").first()).toHaveText(`${SITE}/mcp`);
  const english = page.locator('[lang="en"]').filter({ hasText: "Connect Tieout" });
  await expect(english).toContainText(`${SITE}/mcp`);
  await expect(english).toContainText("verify_filing");
});
