"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type FormEvent, type ReactNode, useState } from "react";
import { useSession } from "@/components/SessionProvider";
import { call, messageOf } from "@/lib/api";
import { useGet } from "@/lib/useGet";

const SCREENS = [
  { href: "/admin", name: "통계" },
  { href: "/admin/uses", name: "기능" },
  { href: "/admin/reports", name: "신고" },
  { href: "/admin/failures", name: "실패" },
  { href: "/admin/accounts", name: "계정" },
  { href: "/admin/notices", name: "공지" },
  { href: "/admin/addresses", name: "접속 IP" },
  { href: "/admin/settings", name: "설정" },
  { href: "/admin/log", name: "운영 기록" },
];

/** 운영 화면의 틀. 볼 수 있는지는 서버가 정하고, 여기서는 그 답에 맞는 화면을 보인다. */
export function AdminFrame({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { session } = useSession();
  const { data, error, reload } = useGet<{ entered: boolean }>(session?.operator ? "/api/admin" : null);
  if (!session) return null;
  if (!session.operator || error?.status === 404) {
    return (
      <main className="wrap page">
        <h1 className="page-title">찾을 수 없는 화면입니다.</h1>
      </main>
    );
  }
  if (error) {
    return (
      <main className="wrap page">
        <p role="alert" className="problem">
          {error.message}
        </p>
      </main>
    );
  }
  if (!data) return null;
  if (!data.entered) return <CodeForm onEntered={reload} />;
  return (
    <main className="wrap page">
      <h1 className="page-title">운영</h1>
      <nav className="tabs admin-tabs" aria-label="운영 화면">
        {SCREENS.map(({ href, name }) => (
          <Link key={href} href={href} className={path === href ? "tab tab-on" : "tab"} aria-current={path === href ? "page" : undefined}>
            {name}
          </Link>
        ))}
      </nav>
      {children}
    </main>
  );
}

function CodeForm({ onEntered }: { onEntered: () => void }) {
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const enter = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      await call<void>("/api/admin/code", { method: "POST", body: { code } });
      onEntered();
    } catch (error) {
      setMessage(messageOf(error));
      setCode("");
    }
    setBusy(false);
  };
  return (
    <main className="wrap login">
      <h1>운영 화면</h1>
      <p className="why">인증 앱에 보이는 여섯 자리 번호를 입력해 주세요.</p>
      <form className="tape" onSubmit={enter}>
        <label className="field">
          인증번호
          <input
            className="num big"
            value={code}
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]{6}"
            maxLength={6}
            required
            autoFocus
            onChange={(event) => setCode(event.target.value)}
          />
        </label>
        {message && (
          <p role="alert" className="problem admin-gap">
            {message}
          </p>
        )}
        <button className="primary" disabled={busy}>
          들어가기
        </button>
      </form>
    </main>
  );
}
