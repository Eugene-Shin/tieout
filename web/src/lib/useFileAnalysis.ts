import { useEffect, useRef, useState } from "react";
import { type Analysis, ApiError, call, messageOf } from "./api";
import { FILE_ANALYSIS_VERSION } from "./operator";
import type { Result } from "./result";
import { modelProgress } from "./view";

export const ANALYSES = "/api/analyses";
const EVERY = 3000;
/** 화면을 보고 있는데 서버에 이만큼 이어서 닿지 않으면 멈춘다. */
const MAX_MISSES = 40;

/**
 * 공시 전 파일의 AI 분석. 서버는 파일을 보관하지 않으므로 답이 모일 때마다 파일을 다시 보낸다. 화면이 꺼지거나
 * 닫혀도 서버는 계속 묻고, 같은 파일을 다시 올리면 이어서 보인다.
 *
 * @param isOpen 로그인했고 이 기능을 열었는지
 */
export function useFileAnalysis(files: File[], isOpen: boolean, onDone: (result: Result) => void) {
  const [note, setNote] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "running" | "failed">("idle");
  /** 이 계정이 맡긴 분석. 다른 파일의 것일 수도 있다. */
  const [kept, setKept] = useState<{ id: string; isMine: boolean } | null>(null);
  const run = useRef(0);

  /** 이용자가 이 파일에 동의했을 때만 부른다. */
  const start = async () => {
    const mine = ++run.current;
    const left = () => run.current !== mine;
    let id = kept?.isMine ? kept.id : null;
    let misses = 0;
    setState("running");
    setNote("AI 분석을 준비하고 있습니다.");
    try {
      if (kept && !kept.isMine) await forget(kept.id);
      if (id && state === "failed") await call(`${ANALYSES}/${id}/again`, { method: "POST" });
      while (!left()) {
        try {
          const now = id ? await call<Analysis>(`${ANALYSES}/${id}`) : null;
          if (left()) return;
          if (now?.state === "FAILED") {
            setNote(now.failure);
            return setState("failed");
          }
          if (now && now.state !== "ANSWERED") {
            setNote(progress(now));
          } else {
            if (now) setNote("AI의 답을 확인해 결과를 만들고 있습니다.");
            const made = await send(files);
            if (left()) return;
            if (made.result) {
              // 받았으니 서버에 남은 답을 지운다. 지우지 못해도 정한 시간이 지나면 지워진다.
              if (id) forget(id).catch(() => undefined);
              setKept(null);
              setNote(null);
              setState("idle");
              return onDone(made.result);
            }
            id = made.id!;
            setKept({ id, isMine: true });
          }
          misses = 0;
        } catch (error) {
          const passing = error instanceof ApiError && (error.status === 0 || (id !== null && error.status >= 500));
          // 휴대폰 화면이 꺼진 동안 끊긴 것은 세지 않는다.
          if (!passing || (!document.hidden && ++misses > MAX_MISSES)) throw error;
        }
        await new Promise((resolve) => setTimeout(resolve, EVERY));
      }
    } catch (error) {
      if (left()) return;
      // 서버가 이미 지운 분석은 처음부터 다시 한다.
      if (error instanceof ApiError && error.status === 404) setKept(null);
      setNote(messageOf(error));
      setState("failed");
    }
  };

  const stop = async () => {
    run.current += 1;
    try {
      if (kept) await forget(kept.id);
      setKept(null);
      setNote(null);
      setState("idle");
    } catch (error) {
      setNote(messageOf(error));
      setState("failed");
    }
  };

  const latest = useRef(start);
  useEffect(() => {
    latest.current = start;
  });
  const [resumes, setResumes] = useState(false);
  useEffect(() => {
    if (!isOpen || !files.length) return;
    let alive = true;
    Promise.all([call<{ analysis: Analysis | null }>(ANALYSES), digest(files)])
      .then(([{ analysis }, file]) => {
        if (!alive || !analysis || run.current) return;
        const isMine = analysis.file === file;
        setKept({ id: analysis.id, isMine });
        setResumes(isMine);
      })
      // 찾지 못하면 이용자가 누를 때 서버가 다시 확인한다.
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [isOpen, files]);
  // 전에 동의하고 시작한 분석이다.
  useEffect(() => {
    if (resumes) void latest.current();
  }, [resumes]);
  // 화면을 나가면 묻는 것만 멈춘다. 분석은 서버에서 계속된다.
  useEffect(
    () => () => {
      run.current += 1;
    },
    [],
  );

  return { note, state, kept, start, stop };
}

export const forget = (id: string) => call<void>(`${ANALYSES}/${id}`, { method: "DELETE" });

async function send(files: File[]) {
  const form = new FormData();
  for (const file of files) form.append("file", file);
  form.append("consent", FILE_ANALYSIS_VERSION);
  return call<{ id?: string; result?: Result }>(ANALYSES, { method: "POST", body: form });
}

/** 고른 순서와 상관없이 같은 파일들이면 같은 값. 서버(AnalysisController)도 똑같이 구한다. */
export async function digest(files: Blob[]): Promise<string> {
  const sha = async (data: BufferSource) =>
    [...new Uint8Array(await crypto.subtle.digest("SHA-256", data))].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  const each = await Promise.all(files.map(async (file) => sha(await file.arrayBuffer())));
  return sha(new TextEncoder().encode(each.sort().join(",")));
}

function progress(now: Analysis): string {
  const state = now.state === "RUNNING" ? "RUNNING" : "QUEUED";
  const item = { stage: "MODEL", state, modelQuestions: now.questions, modelAsked: now.asked, ahead: now.ahead, secondsLeft: now.secondsLeft } as const;
  return modelProgress(item, "화면을 닫아도 계속되고 끝난 뒤 1시간 동안 이어서 볼 수 있습니다");
}
