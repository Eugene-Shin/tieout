"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiError, call } from "./api";

interface Loaded<T> {
  path: string;
  data?: T;
  error?: ApiError;
}

const RETRY_MS = 5000;

/**
 * 주소의 내용을 읽는다. 주소가 null이면 읽지 않는다.
 *
 * @param again 읽은 뒤 몇 밀리초 뒤에 다시 읽을지. 0이면 그만 읽는다. 컴포넌트 밖에 둔 함수여야 한다.
 */
export function useGet<T>(path: string | null, again?: (data: T) => number) {
  const [loaded, setLoaded] = useState<Loaded<T>>();
  const [round, setRound] = useState(0);

  useEffect(() => {
    if (!path) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      let wait = 0;
      try {
        const data = await call<T>(path);
        if (!alive) return;
        setLoaded({ path, data });
        wait = again?.(data) ?? 0;
      } catch (caught) {
        if (!alive) return;
        const error = caught as ApiError;
        // 기다리는 중에 잠깐 끊긴 것이면 보던 화면을 두고 다시 읽는다.
        const passing = again && (error.status === 0 || error.status >= 500);
        setLoaded((before) => (passing && before?.path === path && before.data ? before : { path, error }));
        wait = passing ? RETRY_MS : 0;
      }
      if (wait) timer = setTimeout(load, wait);
    };
    void load();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [path, again, round]);

  const current = loaded?.path === path ? loaded : undefined;
  const reload = useCallback(() => setRound((n) => n + 1), []);
  /** previous는 주소가 바뀌어 새것을 읽는 동안 보여 줄 앞의 내용이다. */
  return { data: current?.data, error: current?.error, previous: loaded?.data, reload };
}
