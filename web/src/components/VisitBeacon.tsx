"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { call } from "@/lib/api";
import { useSession } from "./SessionProvider";

/** 화면을 열 때마다 서버에 알린다. 쿠키를 쓰지 않고, 검색어 같은 주소의 뒷부분은 보내지 않는다. */
export function VisitBeacon() {
  const path = usePathname();
  const { session } = useSession();
  const ready = Boolean(session);
  const sent = useRef<string | null>(null);
  useEffect(() => {
    if (!ready || sent.current === path) return;
    const body = sent.current === null ? { path, ...arrival() } : { path };
    sent.current = path;
    // 세지 못해도 이용자가 할 일은 없다.
    call<void>("/api/visits", { method: "POST", body }).catch(() => undefined);
  }, [ready, path]);
  return null;
}

/** 어디서 들어왔는지. 다른 사이트의 이름과 홍보 링크에 붙인 이름만 본다. */
function arrival() {
  const query = new URLSearchParams(location.search);
  const from = URL.canParse(document.referrer) ? new URL(document.referrer).origin : undefined;
  return {
    referrer: from === location.origin ? undefined : from,
    source: query.get("utm_source") ?? undefined,
    medium: query.get("utm_medium") ?? undefined,
    campaign: query.get("utm_campaign") ?? undefined,
  };
}
