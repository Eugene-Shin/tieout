import { useEffect } from "react";
import { useGet } from "@/lib/useGet";

/** 운영 화면의 내용을 읽는다. 인증번호를 넣은 지 오래되어 막혔으면 화면을 새로 열어 인증번호를 다시 묻는다. */
export function useAdmin<T>(path: string) {
  const got = useGet<T>(path);
  const closed = got.error?.status === 403;
  useEffect(() => {
    if (closed) location.reload();
  }, [closed]);
  return got;
}
