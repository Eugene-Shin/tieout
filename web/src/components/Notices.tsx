"use client";

import Link from "next/link";
import { useState } from "react";
import type { Session } from "@/lib/api";
import { closedNotices, closeNotice } from "@/lib/closedNotices";
import { Close, Megaphone } from "./icons";
import { useSession } from "./SessionProvider";

/** 운영자가 알리는 것마다 배너 하나. 약관 변경과 이용 제한은 닫을 수 없다. */
export function Notices() {
  const { session } = useSession();
  return session?.notices.length ? <Banners notices={session.notices} /> : null;
}

function Banners({ notices }: { notices: Session["notices"] }) {
  const [closed, setClosed] = useState(closedNotices);
  const open = notices.filter(({ id, closable }) => !closable || !closed.includes(id));
  if (open.length === 0) return null;
  return (
    <section aria-label="알림">
      {open.map((notice) => (
        <div key={notice.id} className="banner">
          <div className="wrap">
            <NoticeLine title={notice.title} onClose={notice.closable ? () => setClosed(closeNotice(notice.id)) : undefined} />
          </div>
        </div>
      ))}
    </section>
  );
}

/** 배너의 한 줄. 내용은 공지사항 화면에서 본다. 운영 화면의 미리 보기도 이것을 쓴다. */
export function NoticeLine({ title, onClose }: { title: string; onClose?: () => void }) {
  return (
    <div className="banner-line">
      <Megaphone />
      <p>
        <b>{title}</b> <Link href="/notices">자세히 보기</Link>
      </p>
      {onClose && (
        <button type="button" className="step-button" aria-label={`${title} 닫기`} onClick={onClose}>
          <Close />
        </button>
      )}
    </div>
  );
}
