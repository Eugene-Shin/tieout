"use client";

import { type FormEvent, useState } from "react";
import { NoticeLine } from "@/components/Notices";
import { call } from "@/lib/api";
import { momentText, today } from "@/lib/admin";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { Pager } from "./Pager";
import { useAdmin } from "./useAdmin";

type Kind = "GENERAL" | "TERMS" | "RESTRICTION";

interface Notice {
  id: number;
  account: string | null;
  kind: Kind;
  title: string;
  body: string;
  link: string | null;
  shownFrom: string;
  shownUntil: string;
  withdrawn: boolean;
}

const KINDS: Record<Kind, string> = { GENERAL: "보통", TERMS: "약관 변경", RESTRICTION: "이용 제한" };
/** 자세히 보기로 보낼 수 있는 화면. */
const LINKS = { "": "없음", "/terms": "이용약관", "/privacy": "개인정보 처리방침", "/rules": "규칙", "/notices": "공지사항", "/account": "계정" };

const EMPTY = { kind: "GENERAL" as Kind, number: "", title: "", body: "", link: "", from: "", until: "" };

export function NoticeAdmin() {
  const [page, setPage] = useState(0);
  const { data, previous, error, reload } = useAdmin<{ items: Notice[]; total: number; size: number }>(`/api/admin/notices?page=${page}`);
  const [moving, setMoving] = useState<Notice | null>(null);
  const shown = data ?? previous;
  return (
    <>
      <NoticeForm onPosted={reload} />
      <h2 className="setting-title">올린 공지</h2>
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {shown?.total === 0 && <p className="empty">올린 공지가 없습니다.</p>}
      {shown?.items.map((notice) => (
        <div key={notice.id} className="setting">
          <span>
            <b>{notice.title}</b>
            <small>
              {[
                stateOf(notice),
                KINDS[notice.kind],
                notice.account ? `${notice.account} 계정에만` : "모두에게",
                `${momentText(notice.shownFrom)}부터 ${momentText(notice.shownUntil)}까지`,
              ].join(", ")}
            </small>
          </span>
          <button type="button" className="button" aria-label={`${notice.title} ${notice.withdrawn ? "다시 올리기" : "내리기"}`} onClick={() => setMoving(notice)}>
            {notice.withdrawn ? "다시 올리기" : "내리기"}
          </button>
        </div>
      ))}
      {shown && <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />}
      {moving && (
        <ConfirmDialog
          title={moving.withdrawn ? "이 공지를 다시 올릴까요?" : "이 공지를 내릴까요?"}
          action={moving.withdrawn ? "다시 올리기" : "내리기"}
          onConfirm={async () => {
            await call<void>(`/api/admin/notices/${moving.id}/withdrawn`, { method: "POST", body: { withdrawn: !moving.withdrawn } });
            reload();
          }}
          onClose={() => setMoving(null)}
        >
          <p>{moving.title}</p>
        </ConfirmDialog>
      )}
    </>
  );
}

function stateOf({ withdrawn, shownFrom, shownUntil }: Notice): string {
  const now = new Date().toISOString();
  if (withdrawn) return "내림";
  if (new Date(shownFrom).toISOString() > now) return "예약됨";
  return new Date(shownUntil).toISOString() > now ? "띄우는 중" : "끝남";
}

function NoticeForm({ onPosted }: { onPosted: () => void }) {
  const [draft, setDraft] = useState(EMPTY);
  const [asking, setAsking] = useState(false);
  const from = draft.from || today();
  const change = (changes: Partial<typeof EMPTY>) => setDraft({ ...draft, ...changes });
  const ask = (event: FormEvent) => {
    event.preventDefault();
    setAsking(true);
  };
  return (
    <form className="admin-form" onSubmit={ask}>
      <div className="pair">
        <label className="field">
          종류
          <select value={draft.kind} onChange={(event) => change({ kind: event.target.value as Kind })}>
            {Object.entries(KINDS).map(([kind, name]) => (
              <option key={kind} value={kind}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          받는 계정(비우면 모두)
          <input
            className="num"
            value={draft.number}
            maxLength={8}
            pattern="[0-9a-f]{8}"
            title="계정 번호 여덟 자리"
            required={draft.kind === "RESTRICTION"}
            onChange={(event) => change({ number: event.target.value.toLowerCase().trim() })}
          />
        </label>
      </div>
      <label className="field">
        제목
        <input value={draft.title} maxLength={100} required onChange={(event) => change({ title: event.target.value })} />
      </label>
      <label className="field">
        내용
        <textarea rows={3} value={draft.body} maxLength={1000} required onChange={(event) => change({ body: event.target.value })} />
      </label>
      <label className="field">
        자세히 보기
        <select value={draft.link} onChange={(event) => change({ link: event.target.value })}>
          {Object.entries(LINKS).map(([path, name]) => (
            <option key={path} value={path}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <div className="pair">
        <label className="field">
          시작하는 날
          <input type="date" value={from} min={today()} required onChange={(event) => change({ from: event.target.value })} />
        </label>
        <label className="field">
          끝나는 날(그날까지)
          <input type="date" value={draft.until} min={from} required onChange={(event) => change({ until: event.target.value })} />
        </label>
      </div>
      {(draft.title || draft.body) && (
        <div>
          <p className="muted">미리 보기</p>
          <div className="notices notices-preview">
            <NoticeLine title={draft.title} body={draft.body} link={draft.link || null} />
          </div>
          <p className="fine">
            {draft.kind === "GENERAL" ? "이용자가 닫을 수 있습니다." : "이용자가 닫을 수 없습니다."}
            {draft.kind === "TERMS" && " 약관과 처리방침은 7일 전부터, 이용자에게 불리하거나 중요한 변경은 30일 전부터 알려야 합니다."}
          </p>
        </div>
      )}
      <button className="button button-solid">공지 올리기</button>
      {asking && (
        <ConfirmDialog
          title="이 공지를 올릴까요?"
          action="올리기"
          onConfirm={async () => {
            const { number, link, ...rest } = draft;
            await call<void>("/api/admin/notices", { method: "POST", body: { ...rest, from, number: number || null, link: link || null } });
            setDraft(EMPTY);
            onPosted();
          }}
          onClose={() => setAsking(false)}
        >
          <p>
            {draft.number ? `${draft.number} 계정에만` : "모든 이용자에게"} {from}부터 {draft.until}까지 보입니다.
          </p>
        </ConfirmDialog>
      )}
    </form>
  );
}
