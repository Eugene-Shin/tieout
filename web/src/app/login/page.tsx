"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useSession } from "@/components/SessionProvider";
import { PROVIDER_NAMES, SocialButton } from "@/components/SocialButton";
import { call, messageOf } from "@/lib/api";
import { useIntentKind } from "@/lib/useIntentKind";

export default function Page() {
  const router = useRouter();
  const query = useSearchParams();
  const { session, unavailable, refresh } = useSession();
  const wanted = query.get("next") ?? "/";
  // 다른 사이트로 보내지 않는다.
  const next = /^\/(?![/\\])/.test(wanted) ? wanted : "/";
  const intent = useIntentKind();
  const [problem, setProblem] = useState(query.get("error") ? "로그인하지 못했습니다. 다시 시도해 주세요." : "");
  const [creating, setCreating] = useState(false);
  const signedIn = Boolean(session?.logins);
  useEffect(() => {
    if (signedIn) router.replace(next);
  }, [signedIn, next, router]);

  const create = async () => {
    setCreating(true);
    try {
      await call("/api/account", { method: "POST" });
    } catch (error) {
      setProblem(messageOf(error));
      setCreating(false);
    }
    refresh();
  };

  const pending = session?.pending;
  const providers = (session?.providers ?? []).filter((provider) => provider !== pending);
  return (
    <main className="wrap login">
      <h1>로그인</h1>
      <p className="why">{intent === "batch" ? "여러 건을 검증하려면 로그인이 필요합니다." : "로그인하면 검증 결과가 목록에 저장됩니다."}</p>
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
              <button type="button" className="primary" disabled={creating} onClick={create}>
                새 계정 만들기
              </button>
              {providers.length > 0 && <p>이미 계정이 있다면 쓰던 방법으로 로그인하세요.</p>}
            </div>
          )}
          {providers.map((provider) => (
            <SocialButton key={provider} provider={provider} next={next} connect={Boolean(pending)} />
          ))}
          {(unavailable || (session && !pending && providers.length === 0)) && <p className="problem">지금은 로그인을 이용할 수 없습니다.</p>}
        </div>
      </div>
    </main>
  );
}
