"use client";

import Link from "next/link";
import { useSession } from "./SessionProvider";

/** 약관 변경이나 이용 제한처럼 운영자가 알리는 것. */
export function Notices() {
  const { session } = useSession();
  if (!session?.notices.length) return null;
  return (
    <section className="notices" aria-label="알림">
      <div className="wrap">
        {session.notices.map(({ id, title, body, link }) => (
          <p key={id}>
            <b>{title}</b> {body} {link && <Link href={link}>자세히 보기</Link>}
          </p>
        ))}
      </div>
    </section>
  );
}
