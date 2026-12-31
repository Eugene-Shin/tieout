"use client";

import { useMemo, useState } from "react";
import { ApiError, call } from "./api";
import { presentDetails } from "./present";
import type { Details, Result } from "./result";
import { useGet } from "./useGet";

export interface DetailsState {
  /** 이 결과에 목록이 있는지. 전에 저장한 결과에는 없다. */
  has: boolean;
  data?: Details;
  problem: string;
  /** 대조표의 칸을 열 때 목록을 읽기 시작한다. */
  read: () => void;
  retry: () => void;
  /** 엑셀에 적을 목록. 읽지 않았으면 읽어 온다. */
  load: () => Promise<Details | undefined>;
}

const CHANGED = "검증 결과가 새로 바뀌었습니다. 화면을 새로 고쳐 주세요.";

/**
 * 일치와 검증 불가의 목록. 커서 볼 때만 읽는다.
 *
 * @param path 저장한 결과의 목록 주소. 결과에 목록이 함께 왔으면 쓰지 않는다
 * @param shown 지금 화면이 목록을 보이는지
 */
export function useDetails(result: Result, path: string | undefined, shown: boolean): DetailsState {
  const [wanted, setWanted] = useState(false);
  const key = result.detailsKey;
  const own = result.details;
  const has = Boolean(key && (own ?? path));
  const { data: read, error, reload } = useGet<Details>(has && !own && (wanted || shown) ? path! : null);
  const data = useMemo(() => read && presentDetails(read, result), [read, result]);
  const isSame = data?.key === key;
  return {
    has,
    data: own ?? (isSame ? data : undefined),
    problem: error?.message ?? (data && !isSame ? CHANGED : ""),
    read: () => setWanted(true),
    retry: reload,
    load: async () => {
      if (!has || own) return own;
      const all = isSame && data ? data : presentDetails(await call<Details>(path!), result);
      if (all.key !== key) throw new ApiError(CHANGED, 409);
      return all;
    },
  };
}
