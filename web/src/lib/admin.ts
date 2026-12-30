const MOMENT = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Seoul",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

/** 한국 시각. 예: 2026-12-30 18:10 */
export const momentText = (at: string) => MOMENT.format(new Date(at));

/** 2026-12-30 → 12-30 */
export const dayText = (day: string) => day.slice(5);

export const countText = (count: number) => count.toLocaleString("en-US");

const COUNTRIES = new Intl.DisplayNames("ko", { type: "region", fallback: "code" });

export function countryName(code: string): string {
  try {
    return COUNTRIES.of(code) ?? code;
  } catch {
    return code;
  }
}

/** 세로축의 끝. 반으로 나눠도 정수인 어림수. */
export function axisTop(max: number): number {
  if (max <= 4) return 4;
  const unit = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 4, 6, 8, 10].map((step) => step * unit).find((top) => top >= max && top % 2 === 0)!;
}

/** 걸린 시간(초). 1분이 넘으면 초는 적지 않는다. */
export function spanText(seconds: number): string {
  if (seconds < 60) return `${seconds}초`;
  const minutes = Math.round(seconds / 60);
  const hours = Math.floor(minutes / 60);
  return [hours && `${hours}시간`, minutes % 60 && `${minutes % 60}분`].filter(Boolean).join(" ");
}

/** 한국의 오늘. 예: 2026-12-30 */
export const today = () => momentText(new Date().toISOString()).slice(0, 10);
