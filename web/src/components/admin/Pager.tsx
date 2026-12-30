import { Chevron } from "@/components/icons";

export function Pager({ page, total, size, onMove }: { page: number; total: number; size: number; onMove: (page: number) => void }) {
  const last = Math.max(0, Math.ceil(total / size) - 1);
  if (last === 0) return null;
  return (
    <div className="pages">
      <button type="button" className="step-button" aria-label="이전 쪽" disabled={page === 0} onClick={() => onMove(page - 1)}>
        <Chevron back dim={page === 0} />
      </button>
      <span className="num">
        {page + 1}/{last + 1}
      </span>
      <button type="button" className="step-button" aria-label="다음 쪽" disabled={page >= last} onClick={() => onMove(page + 1)}>
        <Chevron dim={page >= last} />
      </button>
    </div>
  );
}
