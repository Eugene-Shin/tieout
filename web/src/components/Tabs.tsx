export function Tabs<K extends string>({
  tabs,
  selected,
  onSelect,
}: {
  tabs: { key: K; name: string }[];
  selected: K;
  onSelect: (key: K) => void;
}) {
  return (
    <div className="tabs">
      {tabs.map(({ key, name }) => (
        <button key={key} type="button" className={key === selected ? "tab tab-on" : "tab"} aria-pressed={key === selected} onClick={() => onSelect(key)}>
          {name}
        </button>
      ))}
    </div>
  );
}
