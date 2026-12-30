"use client";

import { useState } from "react";
import { Missing } from "@/components/Missing";
import { call, messageOf } from "@/lib/api";
import { useGet } from "@/lib/useGet";

/** 커넥터 심사자가 비밀번호로 들어오는 화면. 심사할 때만 열리고, 심사자가 읽게 영어로 적는다. */
export default function Page() {
  const { error } = useGet<void>("/api/review");
  const [password, setPassword] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  if (error?.status === 404) return <Missing message="화면을 찾을 수 없습니다." />;

  const enter = async () => {
    setBusy(true);
    try {
      await call<void>("/api/review", { method: "POST", body: { password } });
      // 세션이 바뀌었으니 새로 연다.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      location.assign("/list");
    } catch (caught) {
      setProblem(messageOf(caught));
      setBusy(false);
    }
  };
  return (
    <main className="wrap login" lang="en">
      <h1>Reviewer sign-in</h1>
      <p className="why">For connector directory reviewers. After signing in, connect Tieout in the same browser.</p>
      <div className="receipt">
        <div className="slot" />
        <form
          className="tape form"
          onSubmit={(event) => {
            event.preventDefault();
            void enter();
          }}
        >
          {problem && (
            <p role="alert" className="problem">
              {problem}
            </p>
          )}
          <label className="field">
            Password
            <input type="password" autoComplete="off" required value={password} onChange={(event) => setPassword(event.target.value)} />
          </label>
          <p>
            By signing in you agree to the <a href="/terms">terms of service</a> (Korean).
          </p>
          <button type="submit" className="primary" disabled={busy}>
            Sign in
          </button>
        </form>
      </div>
    </main>
  );
}
