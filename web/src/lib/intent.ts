import type { Company, ReportType } from "./api";

/** 새 검증에 적던 내용. */
export interface Batch {
  kind: "batch";
  mode: "company" | "number";
  lines: { text: string; company: Company | null }[];
  /** 한 번에 받는 수를 넘어 넣지 못한 줄의 수. */
  left: number;
  year: number;
  report: ReportType;
}

/** 로그인하러 가기 전에 하려던 일. 로그인하고 돌아오면 이어서 한다. */
export type Intent = Batch | { kind: "analyze"; rceptNo: string };

const KEY = "tieout.intent";
const KEPT_MS = 10 * 60 * 1000;

export function saveIntent(intent: Intent) {
  sessionStorage.setItem(KEY, JSON.stringify({ intent, expires: Date.now() + KEPT_MS }));
}

export function readIntent(): Intent | null {
  const { intent, expires } = JSON.parse(sessionStorage.getItem(KEY) ?? "{}") as { intent?: Intent; expires?: number };
  return intent && Date.now() < (expires ?? 0) ? intent : null;
}

/** 이 일을 하려던 것이면 꺼낸다. */
export function takeIntent<K extends Intent["kind"]>(kind: K): Extract<Intent, { kind: K }> | null {
  const intent = readIntent();
  if (intent?.kind !== kind) return null;
  sessionStorage.removeItem(KEY);
  return intent as Extract<Intent, { kind: K }>;
}
