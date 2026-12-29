"use client";

import { type FormEvent, type ReactNode, useState } from "react";
import { call, messageOf } from "@/lib/api";
import type { Result } from "@/lib/result";
import { useSession } from "./SessionProvider";

const MAX_FILES = 4;
const MAX_BYTES = 30 * 1024 * 1024;
const MAX_TOTAL = 60 * 1024 * 1024;

/** 공시 전 파일을 올린다. children은 맨 위의 설명, options는 버튼 위의 선택. */
export function FileForm({ path, offersModel = false, onDone, options, children }: { path: string; offersModel?: boolean; onDone: (result: Result, files: globalThis.File[]) => void; options?: ReactNode; children: ReactNode }) {
  const [files, setFiles] = useState<globalThis.File[]>([]);
  const [over, setOver] = useState(false);
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const { session } = useSession();

  const choose = (chosen: FileList | null) => {
    setOver(false);
    setProblem("");
    if (chosen?.length) setFiles([...chosen]);
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!files.length) return setProblem("파일을 선택해 주세요.");
    if (files.length > MAX_FILES) return setProblem("파일은 네 개까지 올릴 수 있습니다.");
    if (files.some((file) => file.size > MAX_BYTES)) return setProblem("파일은 하나에 30MB보다 작아야 합니다.");
    if (files.reduce((sum, file) => sum + file.size, 0) > MAX_TOTAL) return setProblem("파일을 모두 합해 60MB보다 작아야 합니다.");
    const form = new FormData();
    for (const file of files) form.append("file", file);
    setSending(true);
    setProblem("");
    try {
      onDone(await call<Result>(path, { method: "POST", body: form }), files);
    } catch (error) {
      setProblem(messageOf(error));
      setSending(false);
    }
  };

  return (
    <form className="form" onSubmit={submit}>
      {children}
      <label
        className={over ? "drop drop-over" : "drop"}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          choose(event.dataTransfer.files);
        }}
      >
        {files.length ? files.map((file) => <b key={file.name}>{file.name}</b>) : <b>파일 선택</b>}
        <span>또는 여기에 끌어다 놓기</span>
        <input type="file" className="sr" multiple accept=".zip,.xlsx,.dsd" onChange={(event) => choose(event.target.files)} />
      </label>
      <dl className="facts">
        <dt>지원 형식</dt>
        <dd>XBRL 압축 파일(zip), DART 편집기 파일(dsd), 정보보호 공시(xlsx). 사업보고서와 감사보고서를 함께 올리면 두 문서의 금액도 비교.</dd>
        <dt>검증 방식</dt>
        <dd>{offersModel && session?.draftAnalysis ? "규칙과 계산으로 검증. AI 분석은 결과 화면에서 따로 동의할 때만." : "규칙과 계산으로만 검증. AI 분석 제외."}</dd>
        <dt>검증 결과</dt>
        <dd>목록에 저장하지 않음. 필요하면 결과 화면에서 내려받기.</dd>
      </dl>
      {/* 보내는 동안 고치면 보낸 것과 화면이 달라진다. */}
      <fieldset className="plain" disabled={sending}>
        {options}
      </fieldset>
      <div className="test-notice">
        <p>
          <b>테스트 중인 서비스입니다.</b> 올린 파일은 {session?.serverLocation ? `${session.serverLocation}에 있는 ` : ""}서버로 전송됩니다. 검증이
          끝나면 바로 삭제하며, 저장하거나 로그에 남기지 않습니다. 파일 내용은 AI{session?.modelProvider ? `와 ${session.modelProvider}` : ""}에 전송하지 않습니다.
        </p>
        <p>올릴 권한이 있는 파일인지 먼저 확인해 주세요. 주민등록번호나 건강정보가 든 파일은 올리지 마세요.</p>
        <label className="agree">
          <input type="checkbox" checked={agreed} disabled={sending} onChange={(event) => setAgreed(event.target.checked)} />
          <span>(필수) 이 파일을 올릴 권한이 있으며, 위 내용을 확인했습니다.</span>
        </label>
      </div>
      <button type="submit" className="primary" disabled={sending || !agreed}>
        {sending ? "검증 중" : "검증하기"}
      </button>
      {problem && (
        <p role="alert" className="problem">
          <span className="v v-n">검증 불가</span> {problem}
        </p>
      )}
    </form>
  );
}
