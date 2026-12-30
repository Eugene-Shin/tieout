import { countText } from "@/lib/admin";

export interface Named {
  name: string;
  count: number;
}

/** 많은 것부터 적은 목록. 막대의 길이는 맨 위의 것과 견준 크기다. */
export function NameList({ title, unit, items, nameOf = (name) => name }: { title: string; unit: string; items: Named[]; nameOf?: (name: string) => string }) {
  const most = Math.max(1, ...items.map(({ count }) => count));
  return (
    <section>
      <h2 className="setting-title">
        {title} <small className="muted">{unit}</small>
      </h2>
      {items.length === 0 && <p className="fine">아직 없습니다.</p>}
      <ul className="name-list">
        {items.map(({ name, count }) => (
          <li key={name}>
            <span>{nameOf(name)}</span>
            <b className="num">{countText(count)}</b>
            <i style={{ width: `${(count / most) * 100}%` }} />
          </li>
        ))}
      </ul>
    </section>
  );
}
