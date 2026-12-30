// 시나리오와 통과 기준(thresholds). run.py가 SCENARIO를 정해 부른다.
import { check, fail, sleep } from "k6";
import http from "k6/http";
import { Counter } from "k6/metrics";

const SITE = "https://tieout.internal";
const EXAMPLES = (__ENV.EXAMPLES || "").split(",");
const SECONDS = Number(__ENV.SECONDS || 60);
const accepted = new Counter("accepted");

const readers = (vus, seconds = SECONDS) => ({
  executor: "constant-vus", exec: "read", vus, duration: `${seconds}s`,
});
// 조회는 어떤 상황에서도 이 안에 답해야 한다.
const READS = {
  "http_req_duration{kind:read}": ["p(95)<500", "p(99)<1000"],
  "http_req_failed{kind:read}": ["rate<0.001"],
};

const plans = {
  usual: {
    scenarios: {
      readers: readers(50),
      requests: { executor: "constant-arrival-rate", exec: "request", rate: 10, timeUnit: "60s",
        duration: `${SECONDS}s`, preAllocatedVUs: 10 },
    },
    thresholds: { ...READS, "http_req_failed{kind:request}": ["rate==0"] },
  },
  rush: {
    scenarios: {
      readers: { executor: "ramping-vus", exec: "read", startVUs: 20,
        stages: [{ duration: "10s", target: 200 }, { duration: `${SECONDS - 10}s`, target: 200 }] },
      requests: { executor: "constant-arrival-rate", exec: "request", rate: 4, timeUnit: "1s",
        duration: "30s", preAllocatedVUs: 50 },
    },
    thresholds: { ...READS, "http_req_failed{kind:request}": ["rate==0"] },
  },
  same: {
    scenarios: {
      requests: { executor: "per-vu-iterations", exec: "requestSame", vus: 100, iterations: 1 },
    },
    thresholds: { "http_req_failed{kind:request}": ["rate==0"] },
  },
  logins: {
    scenarios: { people: { executor: "per-vu-iterations", exec: "login", vus: 100, iterations: 1 } },
    thresholds: { checks: ["rate==1"], "http_req_duration{kind:login}": ["p(95)<3000"] },
  },
  abuse: {
    scenarios: {
      readers: readers(30),
      overLimit: { executor: "constant-vus", exec: "overLimit", vus: 20, duration: `${SECONDS}s` },
      uploads: { executor: "constant-vus", exec: "upload", vus: 8, duration: `${SECONDS}s` },
    },
    thresholds: { ...READS, "checks{kind:abuse}": ["rate==1"] },
  },
  faults: { scenarios: { readers: readers(30) }, thresholds: READS },
};
// 오래 지속은 평소와 같은 사용을 길게 한다.
plans.soak = plans.usual;

export const options = {
  ...plans[__ENV.SCENARIO],
  insecureSkipTLSVerify: true,
  noCookiesReset: true,
  summaryTrendStats: ["med", "p(95)", "p(99)", "max"],
};

const pick = (list) => list[Math.floor(Math.random() * list.length)];
const newNumber = () => `2026${String(Math.floor(Math.random() * 1e10)).padStart(10, "0")}`;

function post(path, body, kind, extra = {}) {
  const jar = http.cookieJar();
  if (!jar.cookiesForURL(SITE)["XSRF-TOKEN"]) http.get(`${SITE}/api/session`, { tags: { kind } });
  const token = jar.cookiesForURL(SITE)["XSRF-TOKEN"][0];
  return http.post(`${SITE}${path}`, body, {
    ...extra, headers: { "X-XSRF-TOKEN": token, ...extra.headers }, tags: { kind },
  });
}

const verify = (target, kind, extra = {}) =>
  post("/api/verifications", JSON.stringify(target),
    kind, { ...extra, headers: { "Content-Type": "application/json" } });

export function login() {
  http.get(`${SITE}/oauth2/authorization/naver`, { tags: { kind: "login" } });
  const made = post("/api/account?terms=2026-12-30.2", null, "login");
  const session = http.get(`${SITE}/api/session`, { tags: { kind: "login" } });
  if (!check(made, { "계정이 생김": (r) => r.status === 204 })
    || !check(session, { "로그인됨": (r) => r.json("logins.0.provider") === "NAVER" })) {
    fail(`로그인하지 못함: ${made.status} ${session.status}`);
  }
}

let loggedIn = false;

/** 보는 사람. 둘 중 하나는 로그인한다. */
export function read() {
  const tags = { tags: { kind: "read" } };
  if (__VU % 2 && !loggedIn) {
    login();
    loggedIn = true;
  }
  const number = pick(EXAMPLES);
  http.get(`${SITE}/`, tags);
  http.get(`${SITE}/api/session`, tags);
  http.get(`${SITE}/api/filings/${number}`, tags);
  http.get(`${SITE}/api/filings/${number}/result`, tags);
  http.get(`${SITE}/api/companies?q=${encodeURIComponent(pick(["삼성", "전자", "한국", "엔"]))}`, tags);
  if (loggedIn) http.get(`${SITE}/api/verifications`, tags);
  sleep(1 + Math.random() * 2);
}

/** 아직 결과가 없는 공시의 검증을 맡긴다. */
export function request() {
  const response = verify({ rceptNo: newNumber() }, "request");
  if (response.status === 202) accepted.add(1);
}

export function requestSame() {
  if (verify({ rceptNo: __ENV.SAME }, "request").status === 202) accepted.add(1);
}

/** 하루 한도를 다 쓴 계정이 멈추지 않고 보낸다. */
export function overLimit() {
  if (!loggedIn) {
    login();
    loggedIn = true;
    // 첫 화면의 예시는 이미 결과가 있어 워커를 거의 쓰지 않는다.
    const rows = Array.from({ length: 50 }, () => ({ rceptNo: pick(EXAMPLES) }));
    rows.forEach((row) => verify(row, "abuse"));
  }
  const response = verify({ rceptNo: pick(EXAMPLES) }, "abuse",
    { responseCallback: http.expectedStatuses(429) });
  const refused = check(response, { "한도를 넘으면 429": (r) => r.status === 429 }, { kind: "abuse" });
  if (!refused) console.warn(`한도를 넘은 요청의 답: ${response.status} ${response.error}`);
}

const JUNK = __ENV.SCENARIO === "abuse" ? new Uint8Array(29 * 1024 * 1024).buffer : null;

/** 공시가 아닌 큰 파일 두 개를 계속 올린다. */
export function upload() {
  const response = http.post(`${SITE}/api/uploads`,
    { file: http.file(JUNK, "a.zip") }, {
      headers: { "X-XSRF-TOKEN": csrf() }, tags: { kind: "abuse" }, timeout: "120s",
      responseCallback: http.expectedStatuses(422, 503),
    });
  const refused = check(response, { "거절하거나 잠시 뒤 오라고 함": (r) => r.status === 422 || r.status === 503 }, { kind: "abuse" });
  if (!refused) console.warn(`업로드의 답: ${response.status} ${response.error}`);
  sleep(0.5);
}

function csrf() {
  const jar = http.cookieJar();
  if (!jar.cookiesForURL(SITE)["XSRF-TOKEN"]) http.get(`${SITE}/api/session`, { tags: { kind: "abuse" } });
  return jar.cookiesForURL(SITE)["XSRF-TOKEN"][0];
}

export function handleSummary(data) {
  return { stdout: JSON.stringify(data) };
}
