import type { Target } from "./api";

/** 로그인하러 가기 전에 하려던 일. 로그인하고 돌아오면 이어서 한다. */
export type Intent = { kind: "batch"; targets: Target[] } | { kind: "analyze"; rceptNo: string };

const KEY = "tieout.intent";
const KEPT_MS = 10 * 60 * 1000;

export function saveIntent(intent: Intent) {
  sessionStorage.setItem(KEY, JSON.stringify({ intent, expires: Date.now() + KEPT_MS }));
}

export function readIntent(): Intent | null {
  const { intent, expires } = JSON.parse(sessionStorage.getItem(KEY) ?? "{}") as { intent?: Intent; expires?: number };
  return intent && Date.now() < (expires ?? 0) ? intent : null;
}

export function takeIntent(): Intent | null {
  const intent = readIntent();
  sessionStorage.removeItem(KEY);
  return intent;
}
