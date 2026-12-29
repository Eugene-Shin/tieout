"use client";

import { useSyncExternalStore } from "react";
import { type Intent, readIntent } from "./intent";

const subscribe = () => () => undefined;

/** 로그인하러 온 까닭. 서버에서 그릴 때는 알 수 없다. */
export function useIntentKind(): Intent["kind"] | null {
  return useSyncExternalStore(
    subscribe,
    () => readIntent()?.kind ?? null,
    () => null,
  );
}
