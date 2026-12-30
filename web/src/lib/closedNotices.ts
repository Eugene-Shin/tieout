const KEY = "tieout.closed-notices";
const KEPT = 50;

/** 이 브라우저에서 닫은 공지. 서버에는 알리지 않는다. */
export function closedNotices(): number[] {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(kept) ? kept.filter((id) => typeof id === "number") : [];
  } catch {
    return [];
  }
}

export function closeNotice(id: number): number[] {
  const closed = [...closedNotices(), id].slice(-KEPT);
  try {
    localStorage.setItem(KEY, JSON.stringify(closed));
  } catch {
    // 저장할 수 없는 브라우저에서는 이 화면에서만 닫힌다.
  }
  return closed;
}
