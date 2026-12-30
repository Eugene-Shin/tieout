export interface Registered {
  /** 적은 줄의 수. */
  lines: number;
  added: number;
}

/** 방금 여러 건을 등록한 결과. 검증 목록에서 한 번 보여 주고, 새로 고치면 사라진다. */
let registered: Registered | null = null;

export function keepRegistered(made: Registered | null) {
  registered = made;
}

export function registeredNow(): Registered | null {
  return registered;
}
