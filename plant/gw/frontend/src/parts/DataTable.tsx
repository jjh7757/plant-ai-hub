// 목록 표. 좁은 화면에서는 가로로 밀린다. 줄을 누를 수 있게 하려면 onRowClick을 준다.
import type { ReactNode } from "react";

export interface Column<T> {
  key: string;
  header: ReactNode;
  render: (row: T, index: number) => ReactNode;
  /** 칸에 붙일 클래스(너비·맞춤) */
  className?: string;
}

export function DataTable<T>({ columns, rows, rowKey, empty = "내용이 없습니다.", onRowClick, rowClass }: {
  columns: Column<T>[]; rows: T[]; rowKey: (row: T, index: number) => string | number; empty?: string;
  onRowClick?: (row: T) => void; rowClass?: (row: T) => string;
}) {
  return (
    <div className="overflow-x-auto border border-line bg-panel">
      <table className="w-full border-collapse text-left">
        <thead>
          <tr className="bg-head">
            {columns.map((c) => <th key={c.key} scope="col" className={`whitespace-nowrap border-b border-line px-2 py-[5px] font-semibold ${c.className ?? ""}`}>{c.header}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && <tr><td colSpan={columns.length} className="px-2 py-6 text-center text-ink-2">{empty}</td></tr>}
          {rows.map((r, i) => (
            <tr key={rowKey(r, i)} className={`border-b border-line-soft ${onRowClick ? "cursor-pointer hover:bg-[#f7f8f9]" : ""} ${rowClass?.(r) ?? ""}`}
              onClick={onRowClick ? () => onRowClick(r) : undefined}>
              {columns.map((c) => <td key={c.key} className={`px-2 py-[5px] align-middle ${c.className ?? ""}`}>{c.render(r, i)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
