"use client";

import { useRouter } from "next/navigation";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { call, messageOf, type Session } from "@/lib/api";
import { takeIntent } from "@/lib/intent";
import { useGet } from "@/lib/useGet";

interface SessionContext {
  /** 아직 읽는 중이면 undefined. */
  session: Session | undefined;
  unavailable: boolean;
  refresh: () => void;
}

const Context = createContext<SessionContext>({ session: undefined, unavailable: false, refresh: () => undefined });

export const useSession = () => useContext(Context);

export function SessionProvider({ children }: { children: ReactNode }) {
  const { data, previous, error, reload } = useGet<Session>("/api/session");
  const session = data ?? previous;
  const problem = useIntent(Boolean(session?.logins), reload);
  return (
    <Context value={{ session, unavailable: Boolean(error), refresh: reload }}>
      {problem && (
        <p role="alert" className="notice wrap">
          {problem}
        </p>
      )}
      {children}
    </Context>
  );
}

/** 로그인하기 전에 하려던 일을 이어서 한다. */
function useIntent(signedIn: boolean, refresh: () => void): string {
  const router = useRouter();
  const [problem, setProblem] = useState("");
  const started = useRef(false);
  const resume = useCallback(async () => {
    const intent = takeIntent();
    try {
      if (intent?.kind === "batch") {
        await call("/api/verifications/batch", { method: "POST", body: { targets: intent.targets } });
        router.replace("/list");
        refresh();
      } else if (intent?.kind === "analyze") {
        const body = { rceptNo: intent.rceptNo, withModel: true };
        const { id } = await call<{ id: string }>("/api/verifications", { method: "POST", body });
        router.replace(`/results/${id}`);
        refresh();
      }
    } catch (error) {
      setProblem(messageOf(error));
    }
  }, [router, refresh]);
  useEffect(() => {
    if (!signedIn || started.current) return;
    started.current = true;
    void resume();
  }, [signedIn, resume]);
  return problem;
}
