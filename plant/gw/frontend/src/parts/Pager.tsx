// 쪽 나눔. `page`는 1부터.
export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const last = Math.max(1, Math.ceil(total / pageSize));
  if (total <= pageSize) return null;
  return (
    <div className="flex items-center justify-center gap-2 py-2" role="navigation" aria-label="쪽 이동">
      <button className="btn" disabled={page <= 1} onClick={() => onPage(page - 1)}>이전</button>
      <span className="text-ink-2">{page} / {last}쪽 (전체 {total.toLocaleString()}건)</span>
      <button className="btn" disabled={page >= last} onClick={() => onPage(page + 1)}>다음</button>
    </div>
  );
}
