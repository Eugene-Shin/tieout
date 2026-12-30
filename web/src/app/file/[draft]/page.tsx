"use client";

import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { FileForm } from "@/components/FileForm";
import { ResultView } from "@/components/ResultView";
import { useSession } from "@/components/SessionProvider";
import type { Result } from "@/lib/result";
import { useGet } from "@/lib/useGet";

interface Asked {
  /** 앱의 설명 문서 주소. */
  app: string;
  appHost: string;
  /** 앱이 스스로 적은 이름. */
  appName: string;
}

/** 외부 AI 서비스가 준 링크로 공시 전 파일을 올린다. 파일은 앱을 거치지 않는다. */
export default function Page() {
  const router = useRouter();
  const { draft } = useParams<{ draft: string }>();
  const { session } = useSession();
  const signedIn = Boolean(session?.logins);
  const [result, setResult] = useState<Result | null>(null);
  const [detailed, setDetailed] = useState(false);
  const path = `/api/drafts/${encodeURIComponent(draft)}`;
  const { data, error } = useGet<Asked>(signedIn ? path : null);
  useEffect(() => {
    if (session && !session.logins) router.replace(`/login?next=${encodeURIComponent(`/file/${draft}`)}`);
  }, [session, draft, router]);

  if (result && data) {
    const sent = detailed ? "금액과 근거를 포함한 결과" : "지적사항과 검증 불가의 수, 지적사항의 종류";
    const note = `파일은 삭제했습니다. 외부 AI 서비스 ${data.appHost}에서 앞으로 30분 동안 ${sent}를 볼 수 있습니다. 이 화면을 나가면 여기서는 결과가 사라지니 필요하면 내려받으세요.`;
    const info = { company: "", rceptNo: null, tag: "공시 전 파일", note, canAnalyze: false };
    return <ResultView result={result} info={info} />;
  }
  return (
    <main className="wrap login">
      <h1>공시 전 파일 올리기</h1>
      {error && (
        <p role="alert" className="problem">
          {error.status === 400 ? "링크가 올바르지 않습니다. 외부 AI 서비스에서 새 링크를 받아 주세요." : error.message}
        </p>
      )}
      {data && (
        <div className="receipt">
          <div className="slot" />
          <div className="tape request">
            <FileForm
              path={`${path}?detailed=${detailed}`}
              onDone={setResult}
              options={
                <fieldset className="scopes" style={{ marginBottom: 18 }}>
                  <legend>외부 AI 서비스에 보낼 것</legend>
                  <p className="asking-note">
                    지적사항과 검증 불가의 수, 지적사항의 종류만 보냅니다. 파일은 보내지 않습니다.
                  </p>
                  <label>
                    <input type="checkbox" checked={detailed} onChange={(event) => setDetailed(event.target.checked)} />
                    <span>
                      자세한 결과도 이 외부 AI 서비스에 보내기
                      <small>
                        켜면 아직 공시하지 않은 금액과 근거가 {data.appHost}의 제공자에게 넘어갑니다. 회사의 정보 관리 규정을 먼저
                        확인하세요.
                      </small>
                    </span>
                  </label>
                </fieldset>
              }
            >
              <p style={{ wordBreak: "keep-all" }}>
                외부 AI 서비스 <b>{data.appHost}</b>({data.appName})에서 요청한 검증입니다. 직접 요청한 것이 아니면 올리지 마세요.
                <small className="address">{data.app}</small>
              </p>
              <p style={{ wordBreak: "keep-all" }}>
                이 링크는 한 번만 쓸 수 있습니다. 외부 AI 서비스에 보여 줄 결과는 서버의 메모리에만 30분 동안 두었다가 지웁니다.
              </p>
            </FileForm>
          </div>
        </div>
      )}
    </main>
  );
}
