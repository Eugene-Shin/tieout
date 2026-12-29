"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useSession } from "./SessionProvider";

export function Header() {
  const path = usePathname();
  const { session } = useSession();
  const signedIn = Boolean(session?.logins);
  const item = (href: string, name: string, on = path === href, className = "") => (
    <Link href={href} className={`nav ${on ? "nav-on" : ""} ${className}`} aria-current={on ? "page" : undefined}>
      {name}
    </Link>
  );
  return (
    <header className="top">
      <div className="wrap">
        <Link href="/" className="logo">
          Tieout
        </Link>
        {item("/", "새 검증")}
        {item(signedIn ? "/list" : "/login?next=/list", "검증 목록", path === "/list")}
        {item("/rules", "규칙")}
        {session && item(signedIn ? "/account" : "/login", signedIn ? "계정" : "로그인", path === "/account" || path === "/login", "nav-end")}
      </div>
    </header>
  );
}
