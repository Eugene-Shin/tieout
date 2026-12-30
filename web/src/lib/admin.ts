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
