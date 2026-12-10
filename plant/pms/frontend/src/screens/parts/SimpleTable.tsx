// 대시보드 목록: 열을 정하면 표를 그린다(시트의 열 정의에서 `columnsOf`로 만들 수도 있다). 행을 누르면 `onRow`.
import type { Field, Json } from "@plant/ui";
import type { ReactNode } from "react";
import { cellText, isNumericCol } from "../../logic/dash";
import { Empty } from "./Section";

export interface TableCol { key: string; label: string; w?: number; num?: boolean; type?: string; render?: (row: Json) => ReactNode }

/** 시트의 열 정의(숨김 칸 제외)를 표 열로. `only`를 주면 그 이름만, 그 순서로. */
export function columnsOf(cols: Field[] | undefined, only?: string[]): TableCol[] {
  const vis = (cols ?? []).filter((c) => !c.hidden);
  const list = only ? only.map((n) => vis.find((c) => c.name === n)).filter((c): c is Field => !!c) : vis;
  return list.map((c) => ({ key: c.name, label: c.label, type: c.type, num: isNumericCol(c.type), w: c.width && c.width > 20 ? c.width : undefined }));
}

export function SimpleTable({ cols, rows, onRow, canRow, rowKey, empty, label }: {
  cols: TableCol[]; rows: Json[]; label: string; empty?: string;
  onRow?: (row: Json) => void; canRow?: (row: Json) => boolean; rowKey?: (row: Json, i: number) => string;
}) {
  if (!rows.length) return <Empty text={empty} />;
  return (
    <div className="overflow-auto">
      <table className="w-full border-collapse" aria-label={label}>
        <thead>
          <tr>{cols.map((c) => <th key={c.key} className="whitespace-nowrap border-b border-line bg-head px-1.5 py-0.5 text-left font-semibold" style={{ textAlign: c.num ? "right" : "left", minWidth: c.w }}>{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const ok = !!onRow && (canRow ? canRow(r) : true);
            return (
              <tr key={rowKey ? rowKey(r, i) : i} className={`border-b border-line-soft ${ok ? "cursor-pointer hover:bg-accent-soft" : ""}`}
                onClick={ok ? () => onRow!(r) : undefined} tabIndex={ok ? 0 : undefined} onKeyDown={ok ? (e) => { if (e.key === "Enter") onRow!(r); } : undefined}>
                {cols.map((c) => (
                  <td key={c.key} className="px-1.5 py-0.5" style={{ textAlign: c.num ? "right" : "left", whiteSpace: c.num ? "nowrap" : undefined }}>
                    {c.render ? c.render(r) : cellText(c.type, r[c.key])}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
