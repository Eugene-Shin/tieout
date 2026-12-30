"use client";

import { type FormEvent, useState } from "react";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { countText, dayText } from "@/lib/admin";
import { call } from "@/lib/api";
import { useAdmin } from "./useAdmin";

interface Shown {
  modelOpen: boolean;
  modelDaily: number | null;
  accountModelDaily: number | null;
  defaultModelDaily: number;
  defaultAccountModelDaily: number;
  usedToday: number;
  withinSpending: boolean;
}

export function Settings() {
  const { data, previous, error, reload } = useAdmin<Shown>("/api/admin/settings");
  const shown = data ?? previous;
  return (
    <>
      {error && (
        <p role="alert" className="problem">
          {error.message}
        </p>
      )}
      {shown && <Form key={JSON.stringify(shown)} shown={shown} onSaved={reload} />}
      <Outside />
    </>
  );
}

type Change = Pick<Shown, "modelOpen" | "modelDaily" | "accountModelDaily">;

function Form({ shown, onSaved }: { shown: Shown; onSaved: () => void }) {
  const [daily, setDaily] = useState(String(shown.modelDaily ?? ""));
  const [account, setAccount] = useState(String(shown.accountModelDaily ?? ""));
  const [change, setChange] = useState<Change | null>(null);
  const ask = (event: FormEvent) => {
    event.preventDefault();
    setChange({ modelOpen: shown.modelOpen, modelDaily: numberOf(daily), accountModelDaily: numberOf(account) });
  };
  const limit = shown.modelDaily ?? shown.defaultModelDaily;
  return (
    <>
      <div className="setting">
        <span>
          <b>AI 분석 {shown.modelOpen ? "켜짐" : "꺼짐"}</b>
          <small>
            오늘 {countText(shown.usedToday)}건 받음, 하루 한도 {countText(limit)}건
            {!shown.withinSpending && ". 서버에 정한 이번 달 지출 한도에 닿아 지금은 켜도 받지 않습니다."}
          </small>
        </span>
        <button type="button" className="button" onClick={() => setChange({ ...shown, modelOpen: !shown.modelOpen })}>
          {shown.modelOpen ? "끄기" : "켜기"}
        </button>
      </div>
      <form className="admin-form admin-gap" onSubmit={ask}>
        <div className="pair">
          <label className="field">
            하루 전체 한도
            <input className="num" type="number" min={0} max={10_000} value={daily} placeholder={`기본값 ${shown.defaultModelDaily}`} onChange={(event) => setDaily(event.target.value)} />
          </label>
          <label className="field">
            계정마다 하루 한도
            <input className="num" type="number" min={0} max={10_000} value={account} placeholder={`기본값 ${shown.defaultAccountModelDaily}`} onChange={(event) => setAccount(event.target.value)} />
          </label>
        </div>
        <p className="fine">비워 두면 서버의 기본값을 씁니다. 0을 적으면 받지 않습니다.</p>
        <button className="button button-solid">한도 바꾸기</button>
      </form>
      {change && (
        <ConfirmDialog
          title={change.modelOpen === shown.modelOpen ? "한도를 바꿀까요?" : change.modelOpen ? "AI 분석을 켤까요?" : "AI 분석을 끌까요?"}
          action={change.modelOpen === shown.modelOpen ? "바꾸기" : change.modelOpen ? "켜기" : "끄기"}
          onConfirm={async () => {
            const { modelOpen, modelDaily, accountModelDaily } = change;
            await call<void>("/api/admin/settings", { method: "POST", body: { modelOpen, modelDaily, accountModelDaily } });
            onSaved();
          }}
          onClose={() => setChange(null)}
        >
          <p>
            {change.modelOpen === shown.modelOpen
              ? `전체 ${change.modelDaily ?? shown.defaultModelDaily}건, 계정마다 ${change.accountModelDaily ?? shown.defaultAccountModelDaily}건으로 바꿉니다. 바로 적용됩니다.`
              : change.modelOpen
                ? "새 분석을 받고, 기다리던 분석도 이어서 합니다."
                : "새 분석을 받지 않고, 기다리던 분석도 켤 때까지 멈춥니다. 지금 묻고 있는 한 건은 이번 차례(길어도 10분쯤)까지 이어집니다."}
          </p>
        </ConfirmDialog>
      )}
    </>
  );
}

const numberOf = (text: string) => (text === "" ? null : Number(text));

/** OpenDART의 하루 한도와, 워커가 스스로 멈추는 수(worker/collectors/opendart.py). */
const DART_LIMIT = 20_000;
const DART_STOP = 18_000;

function Outside() {
  const { data, previous, error } = useAdmin<{ days: { day: string; counts: Record<string, number> }[] }>("/api/admin/uses?days=7");
  const days = (data ?? previous)?.days;
  if (error) return null;
  return (
    <>
      <h2 className="setting-title">외부 API</h2>
      <div className="scroll">
        <table className="admin-table">
          <thead>
            <tr>
              <th>날짜</th>
              <th className="right">OpenDART 호출</th>
              <th className="right">AI에 보낸 질문</th>
              <th className="right">답을 받지 못함</th>
              <th className="right">비율</th>
            </tr>
          </thead>
          <tbody>
            {days?.toReversed().map(({ day, counts }) => {
              const sent = counts.MODEL_SENT ?? 0;
              const refused = counts.MODEL_REFUSED ?? 0;
              return (
                <tr key={day} className="num">
                  <td>{dayText(day)}</td>
                  <td className="right">{countText(counts.DART_CALL ?? 0)}</td>
                  <td className="right">{countText(sent)}</td>
                  <td className="right">{countText(refused)}</td>
                  <td className="right">{sent > 0 ? `${Math.round((refused / sent) * 100)}%` : ""}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="fine">
        OpenDART는 하루 {countText(DART_LIMIT)}건까지 부를 수 있고, 서비스는 {countText(DART_STOP)}건에서 스스로 멈춥니다. 1분쯤 늦게 반영됩니다. 답을 받지 못한 질문은 서버가 붐벼
        거절된 것까지 다시 보낸 횟수마다 셉니다.
      </p>
    </>
  );
}
