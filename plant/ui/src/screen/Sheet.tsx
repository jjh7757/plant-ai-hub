// 시트(그리드). 보이는 행만 그리는 가상 스크롤, 행 상태·선택·셀 편집·키보드 이동·열 너비·합계 행.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as RKeyboardEvent } from "react";
import type { Field, FieldType, Json, SheetDef } from "../api/types";
import { formatByType, isNumericType } from "../logic/format";
import type { Row } from "../logic/rows";
import { resolveCol } from "../logic/fields";
import { FieldEditor, checkValue, displayText, isChecked } from "./FieldEditor";

export const ROW_H = 26;
const HEAD_H = 26;
const OVERSCAN = 8;
const STATE_W = 26;
const CHECK_W = 28;

const DEFAULT_W: Partial<Record<FieldType, number>> = {
  text: 120, textarea: 180, int: 90, qty: 100, price: 100, amount: 110, rate: 80,
  date: 112, yyyymm: 90, datetime: 140, check: 56, code: 120, help: 170, select: 110,
};

export interface SheetProps {
  def: SheetDef;
  rows: Row[];
  total?: Json | null;
  canWrite: boolean;
  canAmount: boolean;
  errors?: Record<string, Record<string, string>>;
  selected: ReadonlySet<string>;
  onSelectedChange: (next: Set<string>) => void;
  onPatch: (rid: string, patch: Json) => void;
  onAddRow?: () => void;
  onHelp: (row: Row, field: Field, q: string) => void;
  onClearHelp: (row: Row, field: Field) => void;
  /** select_query 시트: 행을 눌러 고르면 불린다 */
  onRowPick?: (row: Row) => void;
  /** select_query 시트에서 지금 고른 행 */
  currentRid?: string;
  /** dblclick_jump: 편집할 수 없는 칸을 두 번 눌렀을 때 */
  onRowDoubleClick?: (row: Row) => void;
  onFocusSheet?: () => void;
  /** 값이 바뀔 때마다(422 직후) 첫 오류 칸으로 포커스를 옮긴다. */
  errorFocusSeq?: number;
  height?: number | string;
}

const markOf = { "": "", A: "+", U: "*", D: "-" } as const;
const markTitle = { "": "", A: "추가", U: "수정", D: "삭제" } as const;

export function Sheet(p: SheetProps) {
  const { def, rows, canWrite, canAmount } = p;
  const columns = useMemo(() => def.columns.filter((c) => !c.hidden), [def.columns]);
  const [widths, setWidths] = useState<Record<string, number>>({});
  const widthOf = useCallback((c: Field) => widths[c.name] ?? c.width ?? DEFAULT_W[c.type] ?? 100, [widths]);
  const totalW = STATE_W + CHECK_W + columns.reduce((s, c) => s + widthOf(c), 0);

  const scroller = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(400);
  const [active, setActive] = useState<{ rid: string; col: number } | null>(null);

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    setViewH(el.clientHeight);
    const ro = new ResizeObserver(() => setViewH(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const hasTotal = !!def.total_row;
  const bodyTop = HEAD_H + (hasTotal ? ROW_H : 0);
  const first = Math.max(0, Math.floor((scrollTop - bodyTop) / ROW_H) - OVERSCAN);
  const last = Math.min(rows.length, Math.ceil((scrollTop + viewH - bodyTop) / ROW_H) + OVERSCAN);

  const rowIndex = useMemo(() => new Map(rows.map((r, i) => [r.rid, i])), [rows]);

  const editable = useCallback((row: Row, c: Field) =>
    canWrite && def.editable !== false && !c.readonly && row.state !== "D" && (!c.key_edit || row.state === "A")
    && !(c.amount && row.data[c.name] === null && !canAmount),
  [canWrite, canAmount, def.editable]);

  // 활성 칸을 화면 안으로. 고정 머리줄에 가리지 않게 scroll-padding을 CSS로 준다.
  // 가상 스크롤이라 멀리 있는 행은 아직 그려지지 않았으므로 먼저 세로 위치를 맞춘다.
  useEffect(() => {
    if (!active) return;
    const sc = scroller.current;
    if (!sc) return;
    const idx = rowIndex.get(active.rid);
    if (idx !== undefined) {
      const top = bodyTop + idx * ROW_H;
      if (top < sc.scrollTop + bodyTop || top + ROW_H > sc.scrollTop + sc.clientHeight) {
        sc.scrollTop = Math.max(0, top - sc.clientHeight / 2);
      }
    }
    const el = sc.querySelector<HTMLElement>('[data-active="1"]');
    el?.scrollIntoView({ block: "nearest", inline: "nearest" });
    // 읽기 전용 칸에는 입력 요소가 없어 키 입력을 받을 곳이 필요하다.
    if (el && !el.querySelector("input,select,textarea")) sc.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, rows.length]);

  // 행추가 직후: 새 행의 첫 편집 칸으로
  const addPending = useRef(false);
  useEffect(() => {
    if (!addPending.current) return;
    addPending.current = false;
    const row = rows[rows.length - 1];
    if (!row) return;
    const ci = Math.max(0, columns.findIndex((c) => editable(row, c)));
    setActive({ rid: row.rid, col: ci });
  }, [rows.length]); // eslint-disable-line react-hooks/exhaustive-deps

  // 422 직후: 첫 오류 칸으로
  useEffect(() => {
    if (!p.errorFocusSeq || !p.errors) return;
    for (const r of rows) {
      const e = p.errors[r.rid];
      const ci = e ? columns.findIndex((c) => e[c.name]) : -1;
      if (ci >= 0) { setActive({ rid: r.rid, col: ci }); return; }
    }
  }, [p.errorFocusSeq]); // eslint-disable-line react-hooks/exhaustive-deps

  function move(dr: number, dc: number) {
    if (!rows.length || !columns.length) return;
    const cur = active ?? { rid: rows[0].rid, col: 0 };
    let r = (rowIndex.get(cur.rid) ?? 0) + dr;
    let c = cur.col + dc;
    if (c >= columns.length) { c = 0; r += 1; }
    if (c < 0) { c = columns.length - 1; r -= 1; }
    r = Math.min(rows.length - 1, Math.max(0, r));
    c = Math.min(columns.length - 1, Math.max(0, c));
    setActive({ rid: rows[r].rid, col: c });
  }

  function onKeyDown(e: RKeyboardEvent<HTMLDivElement>) {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    const t = e.target as HTMLElement;
    const tag = t.tagName;
    const isText = tag === "INPUT" && !["checkbox", "date", "month"].includes((t as HTMLInputElement).type);
    switch (e.key) {
      case "ArrowDown": if (tag === "SELECT" || tag === "TEXTAREA") return; e.preventDefault(); move(1, 0); break;
      case "ArrowUp": if (tag === "SELECT" || tag === "TEXTAREA") return; e.preventDefault(); move(-1, 0); break;
      case "ArrowRight": {
        if (isText) { const i = t as HTMLInputElement; if (i.selectionEnd !== i.value.length) return; }
        if (tag === "SELECT" || tag === "TEXTAREA") return;
        e.preventDefault(); move(0, 1); break;
      }
      case "ArrowLeft": {
        if (isText) { const i = t as HTMLInputElement; if (i.selectionStart !== 0) return; }
        if (tag === "SELECT" || tag === "TEXTAREA") return;
        e.preventDefault(); move(0, -1); break;
      }
      case "Tab": e.preventDefault(); move(0, e.shiftKey ? -1 : 1); break;
      case "Enter": if (tag === "TEXTAREA") return; e.preventDefault(); move(e.shiftKey ? -1 : 1, 0); break;
      case " ": {
        if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" || !active) return;
        const row = rows[rowIndex.get(active.rid) ?? -1]; const col = columns[active.col];
        const rc = row && col ? resolveCol(col, row.data) : undefined;
        if (row && rc?.type === "check" && editable(row, rc)) { e.preventDefault(); p.onPatch(row.rid, { [rc.name]: checkValue(rc, !isChecked(row.data[rc.name])) }); }
        break;
      }
    }
  }

  function startResize(e: React.MouseEvent, c: Field) {
    e.preventDefault(); e.stopPropagation();
    const x0 = e.clientX; const w0 = widthOf(c);
    const mv = (ev: MouseEvent) => setWidths((w) => ({ ...w, [c.name]: Math.max(40, w0 + ev.clientX - x0) }));
    const up = () => { window.removeEventListener("mousemove", mv); window.removeEventListener("mouseup", up); };
    window.addEventListener("mousemove", mv); window.addEventListener("mouseup", up);
  }

  const allSelected = rows.length > 0 && rows.every((r) => p.selected.has(r.rid));
  const toggleAll = () => p.onSelectedChange(allSelected ? new Set() : new Set(rows.map((r) => r.rid)));
  const toggleOne = (rid: string) => { const n = new Set(p.selected); if (n.has(rid)) n.delete(rid); else n.add(rid); p.onSelectedChange(n); };

  const stateCol = { position: "sticky", left: 0, zIndex: 1 } as const;
  const checkCol = { position: "sticky", left: STATE_W, zIndex: 1 } as const;

  const slice = rows.slice(first, last);
  return (
    <div className="flex min-h-0 flex-1 flex-col" style={{ height: p.height }} onMouseDown={p.onFocusSheet} onFocus={p.onFocusSheet}>
      <div className="flex h-[26px] shrink-0 items-center gap-2 px-1">
        <span className="font-semibold">{def.label}</span>
        <span className="text-ink-2">{rows.length.toLocaleString()}건</span>
        <span className="flex-1" />
        {def.row_add !== false && def.editable !== false && canWrite && p.onAddRow && (
          <button className="btn" onClick={() => { addPending.current = true; p.onAddRow?.(); }}>행추가</button>
        )}
      </div>
      <div
        ref={scroller} className="sheet-scroll min-h-0 flex-1 outline-none" tabIndex={0} role="grid" aria-label={def.label ?? def.id}
        style={{ scrollPaddingTop: bodyTop + 2, scrollPaddingLeft: STATE_W + CHECK_W + 2 }}
        onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)} onKeyDown={onKeyDown}
      >
        <div className="sheet-hd" style={{ width: totalW }}>
          <div style={{ width: STATE_W, ...stateCol, background: "var(--color-head)" }} />
          <div style={{ width: CHECK_W, ...checkCol, background: "var(--color-head)", textAlign: "center", padding: 0 }}>
            <input type="checkbox" aria-label="전체 선택" checked={allSelected} onChange={toggleAll} />
          </div>
          {columns.map((c) => (
            <div key={c.name} style={{ width: widthOf(c), textAlign: isNumericType(c.type) ? "right" : undefined }} title={c.label}>
              <span className={c.required ? "text-accent" : ""}>{c.required ? "* " : ""}{c.label}</span>
              <span className="col-resize" onMouseDown={(e) => startResize(e, c)} />
            </div>
          ))}
        </div>
        {hasTotal && (
          <div className="sheet-tot" style={{ width: totalW, height: ROW_H }}>
            <div style={{ width: STATE_W + CHECK_W, ...stateCol, background: "#f6f1de" }} />
            {columns.map((c) => {
              const v = p.total?.[c.name];
              const masked = c.amount && (v === null) && !canAmount;
              return (
                <div key={c.name} className={`cell ${isNumericType(c.type) ? "num" : ""}`} style={{ width: widthOf(c) }}>
                  {masked ? "***" : v === undefined || v === null ? "" : isNumericType(c.type) ? formatByType(c, v) : String(v)}
                </div>
              );
            })}
          </div>
        )}
        <div style={{ position: "relative", height: rows.length * ROW_H, width: totalW }}>
          {slice.map((row, k) => {
            const i = first + k;
            const sel = p.selected.has(row.rid);
            const errs = p.errors?.[row.rid];
            return (
              <div key={row.rid} role="row" className={`sheet-row ${sel || p.currentRid === row.rid ? "sel" : ""} ${row.state === "D" ? "del" : ""}`}
                style={{ top: i * ROW_H, width: totalW }}>
                <div className={`cell state-mark state-${row.state}`} title={markTitle[row.state]}
                  style={{ width: STATE_W, ...stateCol, background: sel ? "var(--color-accent-soft)" : "var(--color-panel)", padding: 0, textAlign: "center" }}>
                  {markOf[row.state]}
                </div>
                <div className="cell" style={{ width: CHECK_W, ...checkCol, background: sel ? "var(--color-accent-soft)" : "var(--color-panel)", padding: 0, textAlign: "center" }}>
                  <input type="checkbox" aria-label={`${i + 1}행 선택`} checked={sel} onChange={() => toggleOne(row.rid)} />
                </div>
                {columns.map((col, ci) => {
                  const c = resolveCol(col, row.data); // type_from: 행마다 셀의 종류가 달라진다
                  const isActive = active?.rid === row.rid && active.col === ci;
                  const canEdit = editable(row, c);
                  const err = errs?.[c.name];
                  const masked = !!c.amount && row.data[c.name] === null && !canAmount;
                  const cls = ["cell", isNumericType(c.type) ? "num" : "", def.editable !== false && (c.readonly || (c.key_edit && row.state !== "A")) ? "ro" : "", isActive ? "active" : "", err ? "err" : ""].join(" ");
                  let content: React.ReactNode;
                  if (masked) content = "***";
                  else if (c.type === "check") {
                    content = <input type="checkbox" aria-label={c.label} checked={isChecked(row.data[c.name])} disabled={!canEdit}
                      onChange={(e) => p.onPatch(row.rid, { [c.name]: checkValue(c, e.target.checked) })} />;
                  } else if (isActive && canEdit) {
                    content = (
                      <FieldEditor field={c} data={row.data} readOnly={false} variant="cell" autoFocus error={err}
                        onChange={(patch) => p.onPatch(row.rid, patch)}
                        onHelp={(q) => p.onHelp(row, c, q)} onClear={() => p.onClearHelp(row, c)} />
                    );
                  } else content = displayText(c, row.data);
                  return (
                    <div key={c.name} role="gridcell" className={cls} style={{ width: widthOf(col), textAlign: c.type === "check" ? "center" : undefined, overflow: isActive && c.type === "multi" ? "visible" : undefined }}
                      data-active={isActive ? "1" : undefined} title={err ?? (typeof content === "string" ? content : undefined)}
                      onMouseDown={(e) => {
                        // 기본 동작이 포커스를 시트 바탕으로 가져가 방금 뜬 입력 칸의 포커스를 빼앗지 않게 한다.
                        if (!(e.target as HTMLElement).closest("input,select,textarea")) e.preventDefault();
                        if (!isActive) setActive({ rid: row.rid, col: ci });
                        p.onRowPick?.(row);
                      }}
                      onDoubleClick={() => {
                        if (!canEdit && p.onRowDoubleClick) { p.onRowDoubleClick(row); return; }
                        if (!isActive && c.type === "help" && canEdit) p.onHelp(row, c, "");
                      }}>
                      {content}
                    </div>
                  );
                })}
              </div>
            );
          })}
        </div>
        {rows.length === 0 && <div className="px-3 py-6 text-center text-ink-2" style={{ position: "sticky", left: 0 }}>조회된 내용이 없습니다.</div>}
      </div>
    </div>
  );
}
