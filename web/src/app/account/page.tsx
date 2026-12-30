"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Chevron } from "@/components/icons";
import { useSession } from "@/components/SessionProvider";
import { loginHref, PROVIDER_NAMES } from "@/components/SocialButton";
import { type App, call, messageOf, type Provider, type Scope } from "@/lib/api";
import { useGet } from "@/lib/useGet";

const SCOPES: Record<Scope, string> = { read: "결과 보기", verify: "검증 실행", draft: "공시 전 파일 검증" };
const LOGIN_ERRORS: Record<string, string> = {
  taken: "다른 Tieout 계정에 연결된 로그인입니다.",
  failed: "로그인을 연결하지 못했습니다. 다시 시도해 주세요.",
  duplicate: "이 서비스의 다른 계정이 이미 연결되어 있습니다. 먼저 해제해 주세요.",
};

export default function Page() {
  const router = useRouter();
  const query = useSearchParams();
  const { session, refresh } = useSession();
  const [message, setMessage] = useState(LOGIN_ERRORS[query.get("error") ?? ""] ?? "");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<boolean | null>(null);
  const logins = session?.logins;
  const apps = useGet<App[]>(logins ? "/api/account/apps" : null);
  useEffect(() => {
    if (session && !session.logins) router.replace("/login?next=/account");
  }, [session, router]);
  if (!session || !logins) return null;

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setMessage("");
    try {
      await work();
    } catch (error) {
      setMessage(messageOf(error));
    }
    setBusy(false);
  };
  const disconnect = (provider: Provider) =>
    run(async () => {
      const { failed } = await call<{ failed: Provider[] }>(`/api/account/logins/${provider}`, { method: "DELETE" });
      if (failed.length) {
        setMessage(`Tieout에서는 해제했습니다. ${PROVIDER_NAMES[provider]}의 연결은 ${PROVIDER_NAMES[provider]} 설정에서 직접 끊어 주세요.`);
      }
      refresh();
      apps.reload();
    });
  const removeApp = (id: string) =>
    run(async () => {
      await call<void>(`/api/account/apps?id=${encodeURIComponent(id)}`, { method: "DELETE" });
      apps.reload();
    });
  const address = `${location.origin}/mcp`;
  const copy = () =>
    navigator.clipboard.writeText(address).then(
      () => setCopied(true),
      () => setCopied(false),
    );
  // 남은 화면에 앞사람의 내용이 없게 새로 연다.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  const leave = () => location.assign("/");

  const connected = new Set(logins.map((login) => login.provider));
  const rows = (Object.keys(PROVIDER_NAMES) as Provider[]).filter((provider) => connected.has(provider) || session.providers.includes(provider));
  const usage = [
    { name: "검증", value: session.code },
    { name: "AI 분석", value: session.modelReady ? session.model : null },
  ];
  return (
    <main className="wrap page">
      <div className="account">
        <div className="page-head">
          <h1 className="page-title">계정</h1>
          <button type="button" className="button" disabled={busy} onClick={() => run(() => call<void>("/api/logout", { method: "POST" }).then(leave))}>
            로그아웃
          </button>
        </div>
        {message && (
          <p role="alert" className="problem" style={{ marginBottom: 14 }}>
            {message}
          </p>
        )}
        <div className="tape sheet">
          <h2 className="setting-title">로그인 방법</h2>
          {rows.map((provider) => {
            const on = connected.has(provider);
            const name = PROVIDER_NAMES[provider];
            return (
              <div key={provider} className="setting">
                <span>
                  {name}
                  <small>{on ? "연결됨" : "연결 안 됨"}</small>
                </span>
                {on && logins.length > 1 && (
                  <button type="button" className="button" disabled={busy} aria-label={`${name} 해제`} onClick={() => disconnect(provider)}>
                    해제
                  </button>
                )}
                {!on && (
                  <a className="button" aria-label={`${name} 연결`} href={loginHref(provider, "/account", true)}>
                    연결
                  </a>
                )}
              </div>
            );
          })}
          {logins.length > 1 && (
            <p className="address-note">해제하면 다른 브라우저는 로그아웃되고, 연결한 외부 AI 서비스도 모두 해제됩니다.</p>
          )}
          <h2 className="setting-title">오늘 남은 이용량</h2>
          {usage.map(
            ({ name, value }) =>
              value && (
                <div key={name} className="setting">
                  <span>{name}</span>
                  <span className="num">
                    {value.left}/{value.limit}
                  </span>
                </div>
              ),
          )}
          {(session.appsOpen || Boolean(apps.data?.length)) && <h2 className="setting-title">외부 AI 연결</h2>}
          {session.appsOpen && (
            <>
              <p className="connect-about">Claude, ChatGPT 등에 Tieout을 연결하면 채팅으로 공시 검증을 요청할 수 있습니다.</p>
              <div className="connect-box">
                <div>
                  <span>
                    <small>서버 주소</small>
                    <code>{address}</code>
                    {copied === false && <small role="alert">복사하지 못했습니다. 주소를 직접 선택해 복사해 주세요.</small>}
                  </span>
                  <button type="button" className="button" onClick={copy}>
                    {copied ? "복사됨" : "복사"}
                  </button>
                </div>
                <Link href="/external-ai">
                  연결 방법 보기
                  <Chevron />
                </Link>
              </div>
              <h3 className="connect-list">연결된 서비스</h3>
              {apps.data?.length === 0 && <p className="connect-none">아직 없습니다.</p>}
            </>
          )}
          {apps.error && <p className="problem">{apps.error.message}</p>}
          {apps.data?.map((app) => (
            <div key={app.id} className="setting">
              <span>
                {app.host}
                <small>{app.name}</small>
                <small className="address">{app.id}</small>
                <small>허용한 일: {app.scopes.map((scope) => SCOPES[scope]).join(", ")}</small>
              </span>
              <button type="button" className="button" disabled={busy} aria-label={`${app.host} 연결 해제`} onClick={() => removeApp(app.id)}>
                해제
              </button>
            </div>
          ))}
          <h2 className="setting-title">계정 번호</h2>
          <div className="setting">
            <span className="num">{session.account}</span>
            {session.operator && (
              <Link href="/admin" className="button">
                운영 화면
              </Link>
            )}
          </div>
          <h2 className="setting-title">계정 삭제</h2>
          {confirming ? (
            <div className="confirm">
              <p>삭제하면 되돌릴 수 없습니다. 삭제하시겠습니까?</p>
              <div>
                <button
                  type="button"
                  className="button button-solid"
                  disabled={busy}
                  onClick={() => run(() => call<unknown>("/api/account", { method: "DELETE" }).then(leave))}
                >
                  계정 삭제
                </button>
                <button type="button" className="button" onClick={() => setConfirming(false)}>
                  취소
                </button>
              </div>
            </div>
          ) : (
            <div className="setting">
              <span>검증 목록도 모두 삭제됩니다.</span>
              <button type="button" className="button" onClick={() => setConfirming(true)}>
                삭제
              </button>
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
