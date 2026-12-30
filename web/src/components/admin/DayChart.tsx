"use client";

import { useState } from "react";
import { axisTop, countText, dayText } from "@/lib/admin";

export interface DayValue {
  day: string;
  value: number;
}

const HEIGHT = 140;

/** 날마다의 수를 세운 막대. 축은 하나이고 표로도 읽을 수 있다. */
export function DayChart({ name, days }: { name: string; days: DayValue[] }) {
  const [over, setOver] = useState<number | null>(null);
  const top = axisTop(Math.max(...days.map(({ value }) => value)));
  const last = days.at(-1);
  const shown = (over === null ? undefined : days[over]) ?? last;
  if (!days[0] || !last || !shown) return null;
  return (
    <figure className="chart">
      <figcaption>
        <b>{name}</b>
        <span aria-hidden="true">
          {dayText(shown.day)} <span className="num">{countText(shown.value)}</span>
        </span>
      </figcaption>
      <div className="chart-plot" role="img" aria-label={`${name}: ${days.map(({ day, value }) => `${dayText(day)} ${value}`).join(", ")}`} onPointerLeave={() => setOver(null)}>
        {[1, 0.5, 0].map((part) => (
          <span key={part} className="chart-line num" style={{ bottom: part * HEIGHT }}>
            <span>{countText(top * part)}</span>
          </span>
        ))}
        <div className="chart-bars" style={{ height: HEIGHT }}>
          {days.map(({ day, value }, index) => (
            <span key={day} className={index === over ? "chart-day chart-over" : "chart-day"} onPointerEnter={() => setOver(index)}>
              <i style={{ height: value ? Math.max(2, (value / top) * HEIGHT) : 0 }} />
            </span>
          ))}
        </div>
      </div>
      <div className="chart-ends num">
        <span>{dayText(days[0].day)}</span>
        {days.length > 1 && <span>{dayText(last.day)}</span>}
      </div>
    </figure>
  );
}
