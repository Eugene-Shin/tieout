"use client";

import Link from "next/link";
import { useGet } from "@/lib/useGet";
import { dateText } from "@/lib/view";

interface Past {
  id: number;
  kind: "GENERAL" | "TERMS" | "RESTRICTION";
  title: string;
  body: string;
  link: string | null;
  shownFrom: string;
}

export default function Page() {
  const { data, error } = useGet<Past[]>("/api/notices");
  return (
    <main className="wrap page">
      <div className="account">
        <h1 className="page-title">공지사항</h1>
        {error && (
          <p role="alert" className="problem admin-gap">
            {error.message}
          </p>
        )}
        {data?.length === 0 && <p className="empty">공지가 없습니다.</p>}
        {data?.map((notice) => (
          <article key={notice.id} className="past-notice">
            <h2>{notice.title}</h2>
            <small>
              {dateText(notice.shownFrom)}
              {notice.kind === "RESTRICTION" && " 이 계정에만 보이는 공지"}
            </small>
            <p>{notice.body}</p>
            {notice.link && <Link href={notice.link}>자세히 보기</Link>}
          </article>
        ))}
      </div>
    </main>
  );
}
