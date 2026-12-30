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
  banner: boolean;
  withdrawn: boolean;
}

const KINDS: Record<Kind, string> = { GENERAL: "일반", TERMS: "약관 변경", RESTRICTION: "이용 제한" };
/** 공지사항 화면의 자세히 보기로 보낼 수 있는 화면. */
const LINKS = { "": "없음", "/terms": "이용약관", "/privacy": "개인정보 처리방침", "/rules": "규칙", "/notices": "공지사항", "/account": "계정" };

const EMPTY = { kind: "GENERAL" as Kind, number: "", title: "", body: "", link: "", from: "", until: "", banner: true };

export function NoticeAdmin() {
  const [page, setPage] = useState(0);
  const { data, previous, error, reload } = useAdmin<{ items: Notice[]; total: number; size: number }>(`/api/admin/notices?page=${page}`);
  const [change, setChange] = useState<Change | null>(null);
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
                notice.banner ? "배너" : "공지사항 화면에만",
                notice.account ? `${notice.account} 계정에만` : "모두에게",
                `${momentText(notice.shownFrom)}부터${notice.banner ? ` ${momentText(notice.shownUntil)}까지` : ""}`,
              ].join(", ")}
            </small>
          </span>
          <span className="setting-acts">
            {changesOf(notice).map((next) => (
              <button key={next.action} type="button" className="button" aria-label={`${notice.title} ${next.action}`} onClick={() => setChange(next)}>
                {next.action}
              </button>
            ))}
          </span>
        </div>
      ))}
      {shown && <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />}
      {change && (
        <ConfirmDialog
          title={change.question}
          action={change.action}
          onConfirm={async () => {
            await call<void>(change.path, { method: "POST", body: change.body });
            reload();
          }}
          onClose={() => setChange(null)}
        >
          <p>{change.title}</p>
        </ConfirmDialog>
      )}
    </>
  );
}

interface Change {
  title: string;
  question: string;
  action: string;
  path: string;
  body: { banner: boolean } | { withdrawn: boolean };
}

/** 이미 올린 공지에 할 수 있는 일. 삭제했거나 끝나는 날이 지났으면 배너를 바꿀 수 없다. */
function changesOf({ id, title, shownUntil, banner, withdrawn }: Notice): Change[] {
  const path = `/api/admin/notices/${id}`;
  if (withdrawn) return [{ title, question: "이 공지를 복원할까요?", action: "복원", path: `${path}/withdrawn`, body: { withdrawn: false } }];
  const down = { title, question: "이 공지를 삭제할까요?", action: "공지 삭제", path: `${path}/withdrawn`, body: { withdrawn: true } };
  if (new Date(shownUntil) <= new Date()) return [down];
  return [
    banner
      ? { title, question: "배너에서 내리고 공지사항 화면에만 둘까요?", action: "배너에서 내리기", path: `${path}/banner`, body: { banner: false } }
      : { title, question: `${momentText(shownUntil)}까지 배너로 띄울까요?`, action: "배너로 띄우기", path: `${path}/banner`, body: { banner: true } },
    down,
  ];
}

/** 끝나는 날이 지나면 배너만 없어지고 공지사항 화면에는 남는다. */
function stateOf({ withdrawn, banner, shownFrom, shownUntil }: Notice): string {
  const now = new Date().toISOString();
  if (withdrawn) return "삭제됨";
  if (new Date(shownFrom).toISOString() > now) return "예약됨";
  return banner && new Date(shownUntil).toISOString() <= now ? "배너 끝남" : "올라가 있음";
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
        링크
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
          배너 끝나는 날(그날까지)
          <input type="date" value={draft.until} min={from} required onChange={(event) => change({ until: event.target.value })} />
        </label>
      </div>
      <label className="agree">
        <input type="checkbox" checked={draft.banner} onChange={(event) => change({ banner: event.target.checked })} />
        <span>배너로 띄우기</span>
      </label>
      {draft.title && draft.banner && (
        <div>
          <p className="muted">미리 보기</p>
          <div className="banner banner-preview">
            <NoticeLine title={draft.title} />
          </div>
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
            {draft.number ? `${draft.number} 계정에만` : "모든 이용자에게"} {from}부터 {draft.banner ? `${draft.until}까지 배너로 띄웁니다.` : "공지사항 화면에만 보입니다."}
          </p>
        </ConfirmDialog>
      )}
    </form>
  );
}
