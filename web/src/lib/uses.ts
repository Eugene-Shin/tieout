import { call } from "./api";

/** 서버를 거치지 않고 화면 안에서 쓰는 기능. 서버의 Uses.ON_SCREEN과 같다. */
type Use = "EXCEL" | "MATRIX" | "CONSISTENT" | "UNVERIFIABLE" | "SUGGESTION";

/** 기능을 썼다고 알린다. 무엇을 보고 있었는지는 보내지 않는다. */
export function reportUse(use: Use) {
  // 세지 못해도 이용자가 할 일은 없다.
  call<void>("/api/uses", { method: "POST", body: { use } }).catch(() => undefined);
}
