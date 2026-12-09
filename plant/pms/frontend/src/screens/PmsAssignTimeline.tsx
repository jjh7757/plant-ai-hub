// 06-08 배정현황·06-10 사용자 배정현황: 왼쪽 트리(부서 > 사람 > 작업) + 오른쪽 기간 막대 (설계서 06 5.3절).
// 자료의 모양은 백엔드 `rp/assign.py` 머리 주석과 `rp/screens/s0608.py`가 정답이다. 이 화면은 조회만 한다.
import { ApiError, post, resolveDefaults, useAuth, useShell, type CustomScreenProps, type Json, type JumpResponse } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  assignDates, barTone, parentIds, pct, visibleRows, type AssignRow, type BarTone,
} from "../logic/assign";
import { SCALES, axisFor, axisWidth, barRect, headerRows, parseDay, xOfDay, type Axis, type Scale } from "../logic/timeline";
import { CondBar, monthRangeDefaults } from "./CondBar";

const ROW_H = 26;
const HEAD_H = 20;
const TONE: Record<BarTone, string> = { late: "#c0392b", done: "#2c6fbb", wait: "#9aa0a6", run: "#1f8a8a" };
const HATCH = "repeating-linear-gradient(135deg, #c0392b 0 3px, #f3c9c4 3px 6px)";

interface Result { head: Json | null; rows: AssignRow[] }
interface Col { key: string; label: string; w: number; num?: boolean }

const COLS: Col[] = [
  { key: "plan_days", label: "기간", w: 50, num: true },
  { key: "plan_from", label: "시작", w: 84 },
  { key: "done_rate", label: "완료율", w: 56, num: true },
  { key: "unit_pct", label: "단위(%)", w: 58, num: true },
  { key: "mh", label: "실적공수(MH)", w: 96, num: true },
  { key: "task_cnt", label: "작업 수", w: 84 },
];
const NAME_W = 300;

export default function PmsAssignTimeline({ def, apiPrefix, openCond, fixedCond }: CustomScreenProps) {
  const { user } = useAuth();
  const shell = useShell();
  const condFields = useMemo(() => def.cond ?? [], [def.cond]);
  const sheetCols = def.sheets?.[0]?.columns ?? [];
  const labelOf = (name: string, fb: string) => sheetCols.find((c) => c.name === name)?.label ?? fb;

  const todayStr = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const [cond, setCond] = useState<Json>(() => ({ ...monthRangeDefaults(condFields, resolveDefaults(condFields, user), todayStr), ...(openCond ?? {}), ...(fixedCond ?? {}) }));
  const [res, setRes] = useState<Result | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [compact, setCompact] = useState(false);
  const [scale, setScale] = useState<Scale | null>(null); // null이면 조회조건의 기간 단위를 따른다
  const [sel, setSel] = useState("");

  const query = useCallback(async (c: Json) => {
    const missing = condFields.find((f) => f.required && (c[f.name] === undefined || c[f.name] === null || c[f.name] === ""));
    if (missing) { setErr(`${missing.label}을(를) 먼저 고르세요.`); return; }
    setBusy(true); setErr("");
    try {
      const r = await post<{ head: Json | null; sheets: { tree?: { rows: AssignRow[] } } }>(`${apiPrefix}/query`, { cond: { ...c, ...(fixedCond ?? {}) } });
      setRes({ head: r.head, rows: r.sheets?.tree?.rows ?? [] });
      setCollapsed(new Set());
    } catch (e) { setErr(e instanceof ApiError ? e.message : "조회하지 못했습니다."); }
    finally { setBusy(false); }
  }, [apiPrefix, condFields, fixedCond]);

  // 열릴 때 필수 조건이 채워져 있으면 바로 조회한다(Jump·메뉴로 열린 경우, 06-10의 내 부서 기본값).
  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; void query(cond); } }, [cond, query]);

  const rows = res?.rows ?? [];
  const parents = useMemo(() => parentIds(rows), [rows]);
  const shown = useMemo(() => visibleRows(rows, collapsed), [rows, collapsed]);
  const headScale = (res?.head?.scale as Scale | undefined) ?? "일";
  const sc: Scale = scale ?? (SCALES.includes(headScale) ? headScale : "일");
  const today = (res?.head?.today as string | undefined) ?? todayStr;
  const axis: Axis = useMemo(() => axisFor(assignDates(res?.head ?? null, rows), sc, today), [res, rows, sc, today]);
  const hdr = useMemo(() => headerRows(axis, sc), [axis, sc]);
  const tlW = axisWidth(axis);
  const cols = compact ? [] : COLS;
  const leftW = NAME_W + cols.reduce((a, c) => a + c.w, 0);
  const headTxt = res?.head;

  function toggle(id: string) { setCollapsed((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; }); }

  async function openTask(r: AssignRow) {
    if (r.task_seq == null) return;
    try {
      const j = await post<JumpResponse>(`${apiPrefix}/jump/open_task`, { rows: [r] });
      shell.openScreen(j.key ? { programId: j.program_id, key: j.key } : j.init ? { programId: j.program_id, init: j.init } : { programId: j.program_id, cond: j.cond ?? {} });
    } catch (e) { setErr(e instanceof ApiError ? e.message : "작업 상세를 열지 못했습니다."); }
  }

  const cell = (r: AssignRow, c: Col) => {
    let v: string;
    switch (c.key) {
      case "done_rate": v = r.kind === "task" || r.kind === "unassigned_task" ? `${Math.round(pct(r.done_rate))}%` : ""; break;
      case "mh": v = r.mh == null || r.mh === "" ? "" : `${Number(r.mh).toLocaleString()}${r.mh_prov ? " 잠정" : ""}`; break;
      case "task_cnt": v = r.task_cnt == null ? "" : `${r.task_cnt}${r.delay_cnt ? ` / 지연 ${r.delay_cnt}` : ""}`; break;
      default: v = r[c.key] == null ? "" : String(r[c.key]);
    }
    return <div key={c.key} className="shrink-0 truncate px-1.5" style={{ width: c.w, textAlign: c.num ? "right" : "left", color: c.key === "task_cnt" && r.delay_cnt ? "var(--color-danger)" : undefined }}>{v}</div>;
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 p-2">
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="버튼 줄">
        <button className="btn btn-primary" disabled={busy} onClick={() => void query(cond)}>조회</button>
        <span className="btn-sep" />
        <button className="btn" onClick={() => setCollapsed(new Set(parents))} disabled={!rows.length}>모두 접기</button>
        <button className="btn" onClick={() => setCollapsed(new Set())} disabled={!rows.length}>모두 펴기</button>
        <button className="btn" onClick={() => setCompact((v) => !v)} aria-pressed={compact}>{compact ? "표 열 보이기" : "표 열 줄이기"}</button>
        <span className="btn-sep" />
        <span className="text-ink-2">눈금</span>
        {SCALES.map((s) => <button key={s} className={`btn ${s === sc ? "btn-primary" : ""}`} aria-pressed={s === sc} onClick={() => setScale(s)}>{s}</button>)}
        <span className="flex-1" />
        {busy && <span className="text-ink-2">처리 중...</span>}
      </div>

      <CondBar fields={condFields} cond={cond} programId={def.program_id} readonlyNames={Object.keys(fixedCond ?? {})}
        onChange={(p) => setCond((c) => ({ ...c, ...p }))} onQuery={() => void query(cond)} />

      {err && <div className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger" role="alert">{err}</div>}

      {headTxt && (
        <div className="flex shrink-0 flex-wrap gap-x-5 gap-y-0.5 text-ink-2" aria-label="조회 요약">
          {headTxt.pjt_name ? <span>{String(headTxt.pjt_name)}</span> : null}
          <span>기간 {String(headTxt.date_from ?? "")} ~ {String(headTxt.date_to ?? "")}</span>
          <span>{String(headTxt.org_basis ?? "")}</span>
          <span>사람 {String(headTxt.person_cnt ?? 0)}명</span>
          <span>실적공수 {Number(headTxt.mh_total ?? 0).toLocaleString()} MH{headTxt.has_provisional ? " (잠정 포함)" : ""}</span>
          <Legend />
        </div>
      )}

      <div className="sheet-scroll min-h-[200px] flex-1" role="region" aria-label="배정현황">
        <div style={{ width: leftW + tlW, minWidth: "100%" }}>
          {/* 머리 */}
          <div className="sticky top-0 z-[5] flex" style={{ height: HEAD_H * 2 }}>
            <div className="sticky left-0 z-[6] flex shrink-0 items-end border-b border-r border-line bg-head font-semibold" style={{ width: leftW, height: HEAD_H * 2 }}>
              <div className="shrink-0 truncate px-1.5 pb-0.5" style={{ width: NAME_W }}>{labelOf("name", "작업명")}</div>
              {cols.map((c) => <div key={c.key} className="shrink-0 truncate px-1.5 pb-0.5" style={{ width: c.w, textAlign: c.num ? "right" : "left" }}>{labelOf(c.key, c.label)}</div>)}
            </div>
            <div className="relative shrink-0 border-b border-line bg-head" style={{ width: tlW, height: HEAD_H * 2 }}>
              <SegRow segs={hdr.top} axis={axis} y={0} strong />
              <SegRow segs={hdr.bottom} axis={axis} y={hdr.top.length ? HEAD_H : HEAD_H / 2} />
            </div>
          </div>
          {/* 줄 */}
          <div className="relative">
            {shown.map((r) => {
              const isParent = parents.has(r.row_id);
              const on = sel === r.row_id;
              return (
                <div key={r.row_id} className={`flex border-b border-line-soft ${on ? "bg-accent-soft" : "hover:bg-[#f7f8f9]"}`} style={{ height: ROW_H }}
                  onClick={() => setSel(r.row_id)} onDoubleClick={() => void openTask(r)}>
                  <div className="sticky left-0 z-[2] flex shrink-0 items-center border-r border-line-soft" style={{ width: leftW, background: on ? "var(--color-accent-soft)" : "var(--color-panel)" }}>
                    <div className="flex shrink-0 items-center truncate px-1" style={{ width: NAME_W, paddingLeft: 4 + r.level * 14, fontWeight: r.level < 2 ? 600 : 400 }} title={r.name}>
                      {isParent
                        ? <button className="mr-1 w-3 text-ink-2" aria-label={collapsed.has(r.row_id) ? "펴기" : "접기"} aria-expanded={!collapsed.has(r.row_id)} onClick={(e) => { e.stopPropagation(); toggle(r.row_id); }}>{collapsed.has(r.row_id) ? "▸" : "▾"}</button>
                        : <span className="mr-1 inline-block w-3" />}
                      <span className="truncate">{r.name}</span>
                      {r.badge && <span className="ml-1 shrink-0 border border-line bg-warn-soft px-1 text-[11px] font-normal">{r.badge}</span>}
                    </div>
                    {cols.map((c) => cell(r, c))}
                  </div>
                  <div className="relative shrink-0" style={{ width: tlW, height: ROW_H }}><RowBars r={r} axis={axis} /></div>
                </div>
              );
            })}
            {/* Today 선 */}
            {res && parseDay(today) >= axis.start && parseDay(today) <= axis.end && (
              <div className="pointer-events-none absolute top-0 z-[1] w-px bg-danger" style={{ left: leftW + xOfDay(axis, parseDay(today)) + axis.px / 2, height: "100%" }} title={`Today ${today}`} />
            )}
            {res && shown.length === 0 && <div className="p-4 text-ink-2">조회된 배정이 없습니다.</div>}
            {!res && !err && <div className="p-4 text-ink-2">조건을 고르고 조회하세요.</div>}
          </div>
        </div>
      </div>
    </div>
  );
}

function Legend() {
  const item = (bg: string, t: string) => <span className="inline-flex items-center gap-1"><span className="inline-block h-2.5 w-4" style={{ background: bg }} />{t}</span>;
  return (
    <span className="flex flex-wrap items-center gap-x-3 text-[11px]">
      {item(TONE.run, "진행")}{item(TONE.late, "지연")}{item(TONE.done, "완료")}{item(TONE.wait, "시작전")}{item(HATCH, "예상 초과")}{item("#4a4f55", "겹침")}
    </span>
  );
}

function SegRow({ segs, axis, y, strong }: { segs: { from: number; to: number; label: string }[]; axis: Axis; y: number; strong?: boolean }) {
  return <>{segs.map((s, i) => (
    <div key={i} className="absolute overflow-hidden whitespace-nowrap border-r border-line-soft px-0.5 text-center text-[11px]"
      style={{ left: xOfDay(axis, s.from), width: (s.to - s.from) * axis.px, top: y, height: HEAD_H, lineHeight: `${HEAD_H - 1}px`, fontWeight: strong ? 600 : 400 }}>{(s.to - s.from) * axis.px >= 14 ? s.label : ""}</div>
  ))}</>;
}

function RowBars({ r, axis }: { r: AssignRow; axis: Axis }) {
  const out: ReactNode[] = [];
  if (r.bar) {
    const b = r.bar;
    const plan = barRect(axis, b.from, b.to);
    const tone = TONE[barTone(b.status)];
    if (plan) {
      const done = pct(b.done_rate);
      out.push(
        <div key="plan" className="absolute" style={{ left: plan.x, width: plan.w, top: 7, height: 12, background: `${tone}33`, border: `1px solid ${tone}`, outline: b.is_critical ? "1px solid #b3261e" : undefined }} title={`${b.from} ~ ${b.to}  완료율 ${Math.round(done)}%`}>
          <div style={{ width: `${done}%`, height: "100%", background: tone }} />
        </div>,
      );
      if (b.fc_to && b.fc_to > b.to) {
        const fc = barRect(axis, b.to, b.fc_to);
        if (fc) out.push(<div key="fc" className="absolute" style={{ left: fc.x + Math.min(axis.px, fc.w), width: Math.max(3, fc.w - axis.px), top: 7, height: 12, background: HATCH, opacity: 0.8 }} title={`예상완료 ${b.fc_to}`} />);
      }
      if (b.act_from && b.act_from < b.from) {
        const a = barRect(axis, b.act_from, b.from);
        if (a) out.push(<div key="act" className="absolute" style={{ left: a.x, width: Math.max(3, a.w - axis.px), top: 12, height: 0, borderTop: `2px dotted ${tone}` }} title={`실적시작 ${b.act_from}`} />);
      }
    }
  }
  for (const [i, [a, b]] of (r.bars ?? []).entries()) {
    const rc = barRect(axis, a!, b!);
    if (rc) out.push(<div key={`b${i}`} className="absolute" style={{ left: rc.x, width: rc.w, top: 8, height: 6, background: "#c7ccd1" }} />);
  }
  for (const [i, [a, b]] of (r.overlaps ?? []).entries()) {
    const rc = barRect(axis, a!, b!);
    if (rc) out.push(<div key={`o${i}`} className="absolute" style={{ left: rc.x, width: rc.w, top: 8, height: 6, background: "#4a4f55" }} title={`겹침 ${a} ~ ${b}`} />);
  }
  for (const [i, d] of (r.mh_days ?? []).entries()) {
    const rc = barRect(axis, d, d);
    if (rc) out.push(<div key={`m${i}`} className="absolute rounded-full" style={{ left: rc.x + rc.w / 2 - 1.5, top: 19, width: 3, height: 3, background: "#1f8a8a" }} />);
  }
  return <>{out}</>;
}
