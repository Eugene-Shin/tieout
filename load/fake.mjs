// 부하 시험에서 OpenDART, 네이버 로그인, 모델 서버를 대신한다. 시험 망에는 바깥으로 나가는 길이 없다.
// 설정은 PUT /control, 받은 호출의 수는 GET /control.
import { createSign, generateKeyPairSync, randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";

const FILES = "/filings";
const NAVER = "https://nid.naver.com";
const settings = { dartDelay: 300, dartStatus: 200, modelDelay: 1000, modelStatus: 200 };
const calls = {};
const { publicKey, privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });

// 접수번호마다 진짜 공시 하나를 골라 준다. XBRL과 본문이 모두 있는 것만 쓴다.
const filings = readdirSync(`${FILES}/xbrl`)
  .filter((name) => name.endsWith("_11011.zip"))
  .map((name) => name.slice(0, 14))
  .map((number) => ({
    number,
    xbrl: readFileSync(`${FILES}/xbrl/${number}_11011.zip`),
    document: readFileSync(`${FILES}/document/${number}.zip`),
  }));
const companies = readFileSync(`${FILES}/corp_code/${readdirSync(`${FILES}/corp_code`).find((n) => n.endsWith(".zip"))}`);

const pick = (rcept) => filings.find((f) => f.number === rcept) ?? filings[Number(rcept) % filings.length];
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const encode = (value) => Buffer.from(typeof value === "string" ? value : JSON.stringify(value)).toString("base64url");

function idToken({ client, nonce }) {
  const now = Math.floor(Date.now() / 1000);
  const head = encode({ alg: "RS256", kid: "k" });
  const body = encode({ iss: NAVER, aud: client, sub: randomUUID(), nonce, iat: now, exp: now + 600 });
  return `${head}.${body}.${createSign("RSA-SHA256").update(`${head}.${body}`).sign(privateKey, "base64url")}`;
}

async function text(request) {
  let body = "";
  for await (const part of request) body += part;
  return body;
}

async function answer(request, response) {
  const url = new URL(request.url, `https://${request.headers.host}`);
  const json = (value, status = 200) => {
    response.writeHead(status, { "content-type": "application/json" });
    response.end(JSON.stringify(value));
  };
  const count = (name) => (calls[name] = (calls[name] ?? 0) + 1);

  if (url.pathname === "/control") {
    if (request.method === "PUT") Object.assign(settings, JSON.parse(await text(request)));
    json({ settings, calls });
  } else if (url.pathname.startsWith("/api/")) {
    const endpoint = url.pathname.slice(5);
    const rcept = url.searchParams.get("rcept_no");
    count(endpoint);
    if (rcept) count(`${endpoint} ${rcept}`);
    await sleep(settings.dartDelay);
    if (settings.dartStatus !== 200) return json({}, settings.dartStatus);
    if (endpoint === "corpCode.xml") response.end(companies);
    else if (endpoint === "document.xml") response.end(pick(rcept).document);
    else if (endpoint === "fnlttXbrl.xml") response.end(pick(rcept).xbrl);
    else json({ status: "013", message: "조회된 데이타가 없습니다." });
  } else if (url.pathname === "/oauth2/authorize") {
    const asked = url.searchParams;
    const back = new URL(asked.get("redirect_uri"));
    back.searchParams.set("state", asked.get("state"));
    back.searchParams.set("code", encode({ client: asked.get("client_id"), nonce: asked.get("nonce") }));
    response.writeHead(302, { location: back.href }).end();
  } else if (url.pathname === "/oauth2/token") {
    const code = new URLSearchParams(await text(request)).get("code");
    count("token");
    const id_token = idToken(JSON.parse(Buffer.from(code, "base64url")));
    json({ access_token: "a", refresh_token: "r", token_type: "bearer", expires_in: 3600, id_token });
  } else if (url.pathname === "/oauth2/jwks") {
    json({ keys: [{ ...publicKey.export({ format: "jwk" }), kid: "k", alg: "RS256", use: "sig" }] });
  } else if (url.pathname === "/v1/chat/completions") {
    count("model");
    await sleep(settings.modelDelay);
    if (settings.modelStatus !== 200) return json({}, settings.modelStatus);
    json({
      choices: [{ finish_reason: "stop", message: { role: "assistant", content: "{}" } }],
      usage: { prompt_tokens: 1000, completion_tokens: 500 },
    });
  } else json({}, 404);
}

const safely = (request, response) =>
  answer(request, response).catch((error) => {
    console.error(error);
    response.writeHead(500).end();
  });
https.createServer({ key: readFileSync("/certs/key.pem"), cert: readFileSync("/certs/cert.pem") }, safely).listen(443);
http.createServer(safely).listen(8000);
