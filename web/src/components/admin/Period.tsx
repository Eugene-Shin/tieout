"use client";

const PERIODS = [
  { days: 1, name: "오늘" },
  { days: 7, name: "7일" },
  { days: 30, name: "30일" },
];

export function Period({ days, onChange }: { days: number; onChange: (days: number) => void }) {
  return (
    <div className="filters" role="group" aria-label="기간">
      {PERIODS.map((period) => (
        <button
          key={period.days}
          type="button"
          className={period.days === days ? "filter filter-on" : "filter"}
          aria-pressed={period.days === days}
          onClick={() => onChange(period.days)}
        >
          {period.name}
        </button>
      ))}
    </div>
  );
}
