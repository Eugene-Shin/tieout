export interface Years {
  /** 올해. */
  current: number;
  /** 사업보고서가 대부분 나온 마지막 사업연도. 사업보고서는 결산 뒤 90일까지 내므로 3월까지는 재작년이다. */
  filed: number;
}

/** 한국 시각으로 따진다. */
export function yearsAt(now: Date): Years {
  const [year, month] = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(now).split("-").map(Number) as [number, number];
  return { current: year, filed: month <= 3 ? year - 2 : year - 1 };
}
