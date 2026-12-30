"use client";

import { useSearchParams } from "next/navigation";
import type { Scope } from "@/lib/api";
import { useGet } from "@/lib/useGet";

const SCOPE_NAMES: Record<Scope, { name: string; note: string }> = {
  read: { name: "결과 보기", note: "내 검증 목록과 검증 결과" },
  verify: { name: "검증 실행", note: "공시 검증과 AI 분석 요청. 내 하루 이용량에서 차감됩니다." },
  draft: { name: "공시 전 파일 검증", note: "올리기 링크를 만들고 지적사항의 수와 종류를 봅니다. 파일은 외부 AI 서비스에 전달되지 않고, 금액과 근거는 파일을 올릴 때 허용한 것만 전달됩니다." },
};

interface Asking {
  clientId: string;
  /** 앱이 스스로 적은 이름. 믿을 수 있는 것은 주소의 호스트뿐이다. */
  name: string;
  appHost: string;
  redirectHost: string;
  /** 이용자의 컴퓨터에서 도는 앱. */
  local: boolean;
  scopes: Scope[];
}

const ERRORS: Record<string, string> = {
  app: "외부 AI 서비스의 정보를 확인할 수 없어 연결하지 않았습니다.",
  request: "연결 요청이 올바르지 않거나 이미 끝났습니다. 외부 AI 서비스에서 다시 연결해 주세요.",
};

/** 다른 앱이 내 계정으로 검증을 요청해도 되는지 묻는다. 답은 인가 서버가 폼으로 받는다. */
export default function Page() {
  const query = useSearchParams();
  const state = query.get("state");
  const { data, error } = useGet<Asking>(state ? `/api/connect?state=${encodeURIComponent(state)}` : null);
  const problem = state && error?.status !== 401 ? error?.message : (ERRORS[query.get("error") ?? ""] ?? ERRORS.request);
  if (!data || !state) {
    return (
      <main className="wrap login">
        <h1>외부 AI 연결</h1>
        {problem && (
          <p role="alert" className="problem">
            {problem}
          </p>
        )}
      </main>
    );
  }
  const hidden = (
    <>
      <input type="hidden" name="client_id" value={data.clientId} />
      <input type="hidden" name="state" value={state} />
    </>
  );
  const rows = [
    ["서비스 주소", data.clientId],
    ["서비스가 스스로 적은 이름", data.name],
    ["허용하면 돌아갈 곳", data.local ? `이 컴퓨터 (${data.redirectHost})` : data.redirectHost],
  ];
  return (
    <main className="wrap login">
      <h1>외부 AI 연결</h1>
      <p className="why">
        외부 AI 서비스 <b>{data.appHost}</b>에서 내 계정에 연결하려고 합니다.
      </p>
      <div className="receipt">
        <div className="slot" />
        <div className="tape">
          <dl className="asking">
            {rows.map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          <form method="post" action="/oauth2/authorize">
            {hidden}
            <fieldset className="scopes">
              <legend>허용할 일</legend>
              {data.scopes.map((scope) => (
                <label key={scope}>
                  <input type="checkbox" name="scope" value={scope} defaultChecked />
                  <span>
                    {SCOPE_NAMES[scope].name}
                    <small>{SCOPE_NAMES[scope].note}</small>
                  </span>
                </label>
              ))}
            </fieldset>
            <h2 className="setting-title">개인정보 제공 및 국외 이전 동의</h2>
            <dl className="asking consent">
              {[
                ["받는 자", `외부 AI 서비스 ${data.appHost}의 제공자. 연락처는 제공자의 개인정보 처리방침에서 확인할 수 있습니다.`],
                ["이용 목적", "외부 AI 서비스에서 요청한 검증과 결과의 제공"],
                ["제공 항목", "위에서 허용한 범위의 검증 목록과 검증 결과"],
                ["이전 국가, 시기 및 방법", "제공자가 서버를 운영하는 국가(제공자의 개인정보 처리방침에서 확인). 외부 AI 서비스에서 검증을 요청하거나 결과를 조회할 때마다 암호화된 통신으로 전송합니다."],
                ["보유 기간", "제공자의 약관과 정책에 따름"],
                ["거부할 권리", "동의하지 않을 수 있습니다. 외부 AI 서비스는 연결되지 않지만 Tieout 화면의 기능은 그대로 이용할 수 있습니다."],
              ].map(([name, value]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
            <label className="agree">
              <input type="checkbox" required />
              <span>(필수) 개인정보 제공 및 국외 이전에 동의합니다.</span>
            </label>
            <p className="asking-note">계정 변경과 삭제는 외부 AI 서비스에서 할 수 없습니다. 연결은 계정 화면에서 해제할 수 있습니다.</p>
            {!data.local && data.redirectHost !== data.appHost && (
              <p className="problem">
                서비스의 주소는 <b>{data.appHost}</b>인데 허용하면 다른 사이트인 <b>{data.redirectHost}</b>로 연결 권한이 넘어갑니다. 아는 사이트가 아니면 허용하지 마세요.
              </p>
            )}
            <p className="problem">
              {data.local
                ? "방금 이 컴퓨터에서 직접 시작한 연결일 때만 허용하세요. 다른 프로그램이 이 서비스인 척할 수 있습니다."
                : "직접 시작한 연결일 때만 허용하세요."}
            </p>
            <button type="submit" className="primary">
              동의하고 연결
            </button>
          </form>
          <form method="post" action="/oauth2/authorize">
            {hidden}
            <button type="submit" className="button">
              취소
            </button>
          </form>
        </div>
      </div>
    </main>
  );
}
