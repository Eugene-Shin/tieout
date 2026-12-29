import type { Result } from "./result";

export interface Uploaded {
  result: Result;
  /** AI 분석을 하려면 다시 보내야 한다. 서버에는 남아 있지 않다. */
  files: File[];
}

/** 공시 전 파일과 그 결과. 어디에도 저장하지 않고 이 화면을 떠나면 사라진다. */
let uploaded: Uploaded | null = null;

export function keepUploaded(made: Uploaded | null) {
  uploaded = made;
}

export function uploadedNow(): Uploaded | null {
  return uploaded;
}
