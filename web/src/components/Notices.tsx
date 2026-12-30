"use client";

import Link from "next/link";
import { useState } from "react";
import type { Session } from "@/lib/api";
import { closedNotices, closeNotice } from "@/lib/closedNotices";
import { Close, Megaphone } from "./icons";
import { useSession } from "./SessionProvider";

/** 이보다 많으면 공지사항 화면으로 보낸다. */
const MOST = 2;

/** 운영자가 알리는 것. 약관 변경과 이용 제한은 닫을 수 없다. */
export function Notices() {
  const { session } = useSession();
  return session?.notices.length ? <Band notices={session.notices} /> : null;
}

function Band({ notices }: { notices: Session["notices"] }) {
  const [closed, setClosed] = useState(closedNotices);
  const open = notices.filter(({ id, closable }) => !closable || !closed.includes(id));
  if (open.length === 0) return null;
  return (
    <section className="notices" aria-label="알림">
      <div className="wrap">
        {open.slice(0, MOST).map((notice) => (
          <NoticeLine key={notice.id} {...notice} onClose={notice.closable ? () => setClosed(closeNotice(notice.id)) : undefined} />
        ))}
        {open.length > MOST && (
          <Link href="/notices" className="notices-more">
            공지 {open.length - MOST}개 더 보기
          </Link>
        )}
      </div>
    </section>
  );
}

/** 띠의 한 줄. 운영 화면의 미리 보기도 이것을 쓴다. */
export function NoticeLine({ title, body, link, onClose }: { title: string; body: string; link: string | null; onClose?: () => void }) {
  return (
    <div className="notices-line">
      <Megaphone />
      <p>
        <b>{title}</b> {body} {link && <Link href={link}>자세히 보기</Link>}
      </p>
      {onClose && (
        <button type="button" className="step-button" aria-label={`${title} 닫기`} onClick={onClose}>
          <Close />
        </button>
      )}
    </div>
  );
}
