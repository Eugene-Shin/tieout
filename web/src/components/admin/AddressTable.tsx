"use client";

import { useState } from "react";
import { countText, momentText } from "@/lib/admin";
import { Pager } from "./Pager";
import { Period } from "./Period";
import { useAdmin } from "./useAdmin";

interface Address {
  address: string;
  views: number;
  browsers: number;
  accounts: string | null;
  first: string;
  last: string;
}

export function AddressTable() {
  const [days, setDays] = useState(1);
  const [page, setPage] = useState(0);
  const { data, previous, error } = useAdmin<{ items: Address[]; total: number; size: number }>(`/api/admin/addresses?days=${days}&page=${page}`);
  const shown = data ?? previous;
  return (
    <>
      <Period
        days={days}
        onChange={(next) => {
          setDays(next);
          setPage(0);
        }}
      />
      {error && (
        <p role="alert" className="problem admin-gap">
          {error.message}
        </p>
      )}
      {shown?.total === 0 && <p className="empty">이 기간에 접속한 주소가 없습니다.</p>}
      {shown && shown.total > 0 && (
        <div className="scroll admin-gap">
          <table className="admin-table">
            <thead>
              <tr>
                <th>IP 주소</th>
                <th>로그인한 계정</th>
                <th className="right">화면 조회</th>
                <th className="right">브라우저</th>
                <th>처음 접속</th>
                <th>마지막 접속</th>
              </tr>
            </thead>
            <tbody>
              {shown.items.map((row) => (
                <tr key={row.address} className="num">
                  <td>{row.address}</td>
                  <td className="admin-long">{row.accounts}</td>
                  <td className="right">{countText(row.views)}</td>
                  <td className="right">{countText(row.browsers)}</td>
                  <td>{momentText(row.first)}</td>
                  <td>{momentText(row.last)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {shown && <Pager page={page} total={shown.total} size={shown.size} onMove={setPage} />}
    </>
  );
}
