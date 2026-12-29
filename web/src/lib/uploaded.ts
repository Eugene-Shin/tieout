import type { Result } from "./result";

/** 공시 전 파일의 결과. 어디에도 저장하지 않고 이 화면을 떠나면 사라진다. */
let uploaded: Result | null = null;

export function keepUploaded(result: Result | null) {
  uploaded = result;
}

export function uploadedResult(): Result | null {
  return uploaded;
}
