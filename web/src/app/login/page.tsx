"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useSession } from "@/components/SessionProvider";
import { PROVIDER_NAMES, SocialButton } from "@/components/SocialButton";
import { call, messageOf } from "@/lib/api";
import { TERMS_VERSION } from "@/lib/operator";
import { useIntentKind } from "@/lib/useIntentKind";

export default function Page() {
  const router = useRouter();
  const query = useSearchParams();
  const { session, unavailable, refresh } = useSession();
  const wanted = query.get("next") ?? "/";
  // 다른 사이트로 보내지 않는다. 브라우저는 주소 속의 탭과 줄바꿈을 지우고 읽는다.
  const next = /^\/(?![/\\])[^\\\p{Cc}]*$/u.test(wanted) ? wanted : "/";
  const intent = useIntentKind();
  const [problem, setProblem] = useState(query.get("error") ? "로그인하지 못했습니다. 다시 시도해 주세요." : "");
  const [creating, setCreating] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const signedIn = Boolean(session?.logins);
  // 앱을 연결하러 왔으면 화면이 아니라 인가 서버로 돌아간다.
  const connecting = next.startsWith("/oauth2/authorize?");
  useEffect(() => {
    if (signedIn && connecting) location.replace(next);
    else if (signedIn) router.replace(next);
  }, [signedIn, connecting, next, router]);

  const create = async () => {
    setCreating(true);
    try {
      await call(`/api/account?terms=${TERMS_VERSION}`, { method: "POST" });
    } catch (error) {
      setProblem(messageOf(error));
      setCreating(false);
    }
    refresh();
  };

  const why = connecting
    ? "앱을 연결하려면 로그인이 필요합니다."
    : intent === "batch"
      ? "여러 건을 검증하려면 로그인이 필요합니다."
      : "로그인하면 검증 결과가 목록에 저장됩니다.";
  const pending = session?.pending;
  const providers = (session?.providers ?? []).filter((provider) => provider !== pending);
  return (
    <main className="wrap login">
      <h1>로그인</h1>
      <p className="why">{why}</p>
      <div className="receipt">
        <div className="slot" />
        <div className="tape">
          {problem && (
            <p role="alert" className="problem">
              {problem}
            </p>
          )}
          {pending && (
            <div className="pending">
              <b>이 {PROVIDER_NAMES[pending]} 계정으로 만든 Tieout 계정이 없습니다.</b>
              <p className="pending-note">
                이용약관과 개인정보 처리방침을 확인해 주세요. Tieout은 이름과 이메일을 받지 않으며, 로그인 식별자와 검증 목록을{" "}
                {session.serverLocation ? `${session.serverLocation}에 있는 ` : ""}서버에 보관합니다.
              </p>
              <div className="pending-links">
                <a href="/terms" target="_blank">
                  이용약관 보기
                </a>
                <a href="/privacy" target="_blank">
                  개인정보 처리방침 보기
                </a>
              </div>
              <label className="agree">
                <input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} />
                <span>(필수) 만 18세 이상이며, 이용약관에 동의합니다.</span>
              </label>
              <button type="button" className="primary" disabled={creating || !agreed} onClick={create}>
                새 계정 만들기
              </button>
              {providers.length > 0 && <p className="pending-other">이미 계정이 있다면 쓰던 방법으로 로그인하세요.</p>}
            </div>
          )}
          {providers.map((provider) => (
            <SocialButton key={provider} provider={provider} next={next} connect={Boolean(pending)} />
          ))}
          {(unavailable || (session && !pending && providers.length === 0)) && <p className="problem">지금은 로그인을 이용할 수 없습니다.</p>}
        </div>
      </div>
      <p className="fine">
        로그인 식별자를 처리하는 방법은 <Link href="/privacy">개인정보 처리방침</Link>에 있습니다.
      </p>
    </main>
  );
}
