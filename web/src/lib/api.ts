/** 백엔드 API를 부른다. 같은 주소에 있어 쿠키가 함께 간다. */

export type Provider = "NAVER" | "KAKAO" | "GOOGLE";
export type ReportType = "ANNUAL" | "HALF" | "Q1" | "Q3";

export interface Usage {
  limit: number;
  left: number;
  resetsAt: string;
}

export interface Session {
  /** 계정 번호의 앞부분. 문의하거나 운영자로 지정할 때 쓴다. */
  account: string | null;
  /** 운영 화면을 쓸 수 있는지. */
  operator: boolean;
  /** 로그인하지 않았으면 null. */
  logins: { provider: Provider; createdAt: string }[] | null;
  providers: Provider[];
  /** 처음 보는 로그인이라 새 계정을 만들지 연결할지 고르는 중이다. */
  pending: Provider | null;
  modelReady: boolean;
  /** AI 분석을 하면 공시 내용을 받는 외부 회사. */
  modelProvider: string | null;
  /** 공시 전 파일도 이용자가 동의하면 AI로 분석하는지. */
  draftAnalysis: boolean;
  /** 외부 AI 서비스를 계정에 연결할 수 있는지. */
  appsOpen: boolean;
  /** 올린 파일이 전송되는 서버가 있는 곳. */
  serverLocation: string | null;
  /** 운영자의 알림. link는 자세한 내용이 있는 화면, closable은 이용자가 닫을 수 있는지. */
  notices: { id: number; title: string; body: string; link: string | null; closable: boolean }[];
  reports: ReportType[];
  code: Usage;
  model: Usage | null;
}

/** 연결한 앱에 허용한 일. */
export type Scope = "read" | "verify" | "draft";

/** 내 계정에 연결한 앱. name은 앱이 스스로 적은 이름이다. */
export interface App {
  id: string;
  name: string;
  host: string;
  connectedAt: string;
  scopes: Scope[];
}

export interface Company {
  corpCode: string;
  name: string;
  stockCode: string;
  /** 상장폐지된 회사. */
  delisted: boolean;
}

/** 적은 이름이 어느 회사인지. 하나로 정하지 못했으면 company는 null이고 candidates에서 고른다. */
export interface Match {
  company: Company | null;
  candidates: Company[];
}

export interface Verification {
  id: string;
  company: string | null;
  title: string | null;
  year: number | null;
  report: ReportType | null;
  rceptNo: string | null;
  withModel: boolean;
  stage: "CODE" | "MODEL";
  state: "QUEUED" | "RUNNING" | "DONE" | "FAILED";
  step: "FETCH" | "VERIFY" | "MODEL" | null;
  failure: string | null;
  modelFailure: string | null;
  issues: number | null;
  errors: number | null;
  unverifiable: number | null;
  model: string | null;
  newYear: number | null;
  createdAt: string;
  /** AI 분석에서 물을 질문의 수와 지금까지 물은 수. */
  modelQuestions: number | null;
  modelAsked: number | null;
  /** AI 분석의 차례를 기다릴 때 앞에 있는 분석의 수. */
  ahead: number | null;
  /** 기다릴 때는 시작까지, 분석할 때는 끝까지 남은 시간의 어림(초). */
  secondsLeft: number | null;
}

/** 공시 전 파일의 AI 분석. */
export interface Analysis {
  id: string;
  /** 같은 파일인지 알아보는 SHA-256. */
  file: string;
  /** 이만큼 지나면 서버에서 지운다(초). */
  keptSeconds: number;
  /** ANSWERED이면 파일을 다시 보내 결과를 만든다. */
  state: "WAITING" | "RUNNING" | "ANSWERED" | "FAILED";
  questions: number;
  asked: number;
  ahead: number | null;
  secondsLeft: number | null;
  failure: string | null;
}

export interface VerificationPage {
  items: Verification[];
  total: number;
  size: number;
}

export interface Filing {
  rceptNo: string;
  company: string;
  title: string;
  issues: number;
  errors: number;
  unverifiable: number;
  model: string | null;
  createdAt: string;
}

export type Target =
  | { rceptNo: string; withModel?: boolean }
  | { company: string; corpCode?: string; year: number; report: ReportType; withModel?: boolean };

/** 고르는 칸에도 이 순서로 보인다. */
export const REPORT_NAMES: Record<ReportType, string> = {
  ANNUAL: "사업보고서",
  Q1: "1분기보고서",
  HALF: "반기보고서",
  Q3: "3분기보고서",
};

export class ApiError extends Error {
  constructor(
    message: string,
    /** 서버에 닿지 못했으면 0. */
    readonly status: number,
  ) {
    super(message);
  }
}

const UNREACHABLE = "서버에 연결할 수 없습니다. 잠시 뒤 다시 시도해 주세요.";

export async function call<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const { method = "GET", body } = options;
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-XSRF-TOKEN"] = await csrfToken();
  const form = body instanceof FormData;
  if (body !== undefined && !form) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: form ? body : body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    throw new ApiError(UNREACHABLE, 0);
  }
  const text = await response.text();
  if (!response.ok) throw new ApiError(problemOf(text) ?? UNREACHABLE, response.status);
  return (text ? JSON.parse(text) : undefined) as T;
}

/** 서버가 이용자에게 보여 주려고 적은 글. 앞의 프록시가 낸 오류에는 없다. */
function problemOf(text: string): string | null {
  try {
    const { detail } = JSON.parse(text) as { detail?: unknown };
    return typeof detail === "string" ? detail : null;
  } catch {
    return null;
  }
}

async function csrfToken(): Promise<string> {
  const read = () => /(?:^|; )XSRF-TOKEN=([^;]+)/.exec(document.cookie)?.[1];
  // 쿠키는 처음 부른 API가 준다.
  if (!read()) await fetch("/api/session", { cache: "no-store" }).catch(() => undefined);
  return decodeURIComponent(read() ?? "");
}

export function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : UNREACHABLE;
}
