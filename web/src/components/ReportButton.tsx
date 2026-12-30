"use client";

import { useEffect, useState } from "react";
import { call } from "@/lib/api";
import { EMAIL } from "@/lib/operator";
import type { Issue } from "@/lib/result";
import { describeIssue } from "@/lib/view";
import { ConfirmDialog } from "./ConfirmDialog";
import { Siren } from "./icons";

/** 이상한 판정을 운영자에게 알리는 단추. 화면 오른쪽 아래에 늘 떠 있다. issue가 없으면 결과 전체에 대한 것이다. */
export function ReportButton({ rceptNo, issue }: { rceptNo: string | null; issue?: Issue }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [sent, setSent] = useState(false);
  useEffect(() => {
    if (!sent) return;
    const timer = setTimeout(() => setSent(false), 5000);
    return () => clearTimeout(timer);
  }, [sent]);
  const view = issue && describeIssue(issue);
  // 공시 전 파일이면 항목 이름도 보내지 않는다.
  const about = issue && { rule: issue.rule, verdict: issue.verdict, item: rceptNo ? [view!.name, view!.where].join(", ").slice(0, 300) : null };
  return (
    <div className="report-bar">
      {sent && (
        <p role="status" className="report-sent">
          알려 주셔서 고맙습니다. 확인하겠습니다.
        </p>
      )}
      <button type="button" className="report" aria-label="판정 신고" title="판정 신고" onClick={() => setOpen(true)}>
        <Siren />
      </button>
      {open && (
        <ConfirmDialog
          title="어떤 점이 이상한가요?"
          action="보내기"
          ready={note.trim() !== ""}
          onConfirm={async () => {
            await call<void>("/api/reports", { method: "POST", body: { rceptNo, ...about, note: note.trim() } });
            setNote("");
            setSent(true);
          }}
          onClose={() => setOpen(false)}
        >
          {!rceptNo && <p>파일 내용은 함께 보내지 않습니다. 회사 이름이나 금액처럼 공개되지 않은 내용은 적지 말아 주세요.</p>}
          <div className="field report-note">
            <textarea rows={4} maxLength={1000} aria-label="신고 내용" value={note} onChange={(event) => setNote(event.target.value)} />
          </div>
          <p className="fine">
            이름이나 연락처는 적지 말아 주세요. 보내신 분을 기록하지 않아 답장할 수 없습니다. 답이 필요하면 {EMAIL}로 알려 주세요. 보내신 내용은 1년 뒤 삭제합니다.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
