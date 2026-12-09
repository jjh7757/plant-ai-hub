// 05-09 납기·출하 일정: 왼쪽 호기 표 + 오른쪽 타임라인(설계서 05 5.9절). 호기마다 한 줄에
// 계획 막대·예상 막대(빗금), 납품예정일(현재·최초)·예상 출하일·게이트·납품일 표식과 오늘 선을 그린다.
// 자료의 모양은 백엔드 `mf/screens/s0509.py`·`mf/due_view.py`의 머리 주석이 정답이다. 이 화면은 조회만 하고 일정은 02에서 고친다.
import { ApiError, post, resolveDefaults, useAuth, useShell, type CustomScreenProps, type Json, type JumpResponse, type QueryResponse } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { groupByUnit, isLate, JUDGE_BADGE, NO_BADGE, pressBadge, timelineDates, toneColor, type BadgeState, type TlRow, type UnitMarks } from "../logic/delivery";
import { jumpRequest } from "../logic/target";
import { SCALES, axisFor, axisWidth, barRect, headerRows, parseDay, xOfDay, type Axis, type Scale } from "../logic/timeline";
import { CondBar, monthRangeDefaults } from "./CondBar";
import { Badge } from "./parts/Section";

const ROW_H = 38;
const HEAD_H = 20;
const HATCH = (c: string) => `repeating-linear-gradient(135deg, ${c} 0 3px, #ffffff 3px 6px)`;
const GATE_COLOR: Record<string, string> = { 통과: "#2e8b57", 조건부: "#c77700", 진행: "#2c6fbb", 반려: "#c0392b", 대기: "#8d939a", 스킵: "#8d939a" };

interface Col { key: string; w: number; num?: boolean }
const COLS: Col[] = [
  { key: "pjt_name", w: 170 }, { key: "unit_text", w: 66 }, { key: "deliv_plan_date", w: 82 }, { key: "fc_ship_date", w: 82 },
  { key: "float_text", w: 64, num: true }, { key: "due_judge", w: 58 }, { key: "module_text", w: 52, num: true }, { key: "stage_name", w: 84 },
];
const LEFT_W = COLS.reduce((a, c) => a + c.w, 0);

interface Result { head: Json | null; units: Json[]; timeline: TlRow[]; badges: Record<string, number> }

export default function PmsDeliveryTimeline({ def, apiPrefix, openCond, fixedCond }: CustomScreenProps) {
  const { user } = useAuth();
  const shell = useShell();
  const condFields = useMemo(() => def.cond ?? [], [def.cond]);
  const sheetCols = def.sheets?.find((s) => s.id === "units")?.columns ?? [];
  const labelOf = (name: string) => sheetCols.find((c) => c.name === name)?.label ?? name;

  const todayStr = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const [cond, setCond] = useState<Json>(() => ({ ...monthRangeDefaults(condFields, resolveDefaults(condFields, user), todayStr), ...(openCond ?? {}), ...(fixedCond ?? {}) }));
  const [res, setRes] = useState<Result | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [scale, setScale] = useState<Scale>("주");
  const [sel, setSel] = useState<number | null>(null);
  const [badge, setBadge] = useState<BadgeState>(NO_BADGE);
  const scroller = useRef<HTMLDivElement>(null);

  const query = useCallback(async (c: Json) => {
    setBusy(true); setErr("");
    try {
      const r = await post<QueryResponse>(`${apiPrefix}/query`, { cond: { ...c, ...(fixedCond ?? {}) } });
      setRes({ head: r.head, units: r.sheets?.units?.rows ?? [], timeline: (r.sheets?.timeline?.rows ?? []) as TlRow[], badges: r.badges ?? {} });
    } catch (e) { setErr(e instanceof ApiError ? e.message : "조회하지 못했습니다."); }
    finally { setBusy(false); }
  }, [apiPrefix, fixedCond]);

  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; void query(cond); } }, [cond, query]);

  const today = (res?.head?.today as string | undefined) ?? todayStr;
  const marks = useMemo(() => groupByUnit(res?.timeline ?? []), [res]);
  const axis: Axis = useMemo(() => axisFor(timelineDates(res?.timeline ?? [], res?.units ?? []), scale, today), [res, scale, today]);
  const hdr = useMemo(() => headerRows(axis, scale), [axis, scale]);
  const tlW = axisWidth(axis);
  const showLabels = axis.px >= 2.4;

  function press(id: string) {
    const r = pressBadge(cond, def.badges ?? [], id, badge);
    setCond(r.cond); setBadge(r.state); void query(r.cond);
  }

  function goToday() {
    const el = scroller.current;
    if (el) el.scrollLeft = Math.max(0, LEFT_W + xOfDay(axis, parseDay(today)) - el.clientWidth / 2);
  }

  async function jump(id: "open_unit" | "open_task", row: Json) {
    try {
      const j = await post<JumpResponse>(`${apiPrefix}/jump/${id}`, { rows: [row] });
      shell.openScreen(jumpRequest(j));
    } catch (e) { setErr(e instanceof ApiError ? e.message : "화면을 열지 못했습니다."); }
  }

  const cell = (u: Json, c: Col) => {
    const v = u[c.key];
    let body: React.ReactNode;
    if (c.key === "pjt_name") body = <div className="min-w-0"><div className="truncate font-semibold" title={String(v ?? "")}>{String(v ?? "")}</div><div className="truncate text-[11px] text-ink-2">{String(u.pjt_no ?? "")}</div></div>;
    else if (c.key === "due_judge") body = v ? <Badge tone={JUDGE_BADGE[String(v)] ?? "gray"}>{String(v)}</Badge> : null;
    else if (c.key === "float_text") body = <span style={{ color: isLate(u.float_days) ? "var(--color-danger)" : undefined }}>{String(v ?? "")}</span>;
    else body = <span>{v == null ? "" : String(v).slice(0, 10)}</span>;
    return <div key={c.key} className="shrink-0 truncate px-1.5" style={{ width: c.w, textAlign: c.num ? "right" : "left" }}>{body}</div>;
  };

  const units = res?.units ?? [];
  const head = res?.head;
  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 p-2">
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="버튼 줄">
        <button className="btn btn-primary" disabled={busy} onClick={() => void query(cond)}>조회</button>
        <span className="btn-sep" />
        <span className="text-ink-2">눈금</span>
        {SCALES.map((s) => <button key={s} className={`btn ${s === scale ? "btn-primary" : ""}`} aria-pressed={s === scale} onClick={() => setScale(s)}>{s}</button>)}
        <button className="btn" onClick={goToday} disabled={!res}>Today</button>
        <button className="btn" onClick={() => window.print()}>인쇄</button>
        <span className="flex-1" />
        {busy && <span className="text-ink-2">처리 중...</span>}
      </div>

      <CondBar fields={condFields} cond={cond} programId={def.program_id} readonlyNames={Object.keys(fixedCond ?? {})}
        onChange={(p) => { setCond((c) => ({ ...c, ...p })); if (badge.id && Object.keys(p).some((k) => k in badge.saved)) setBadge(NO_BADGE); }} onQuery={() => void query(cond)} />

      {(def.badges?.length ?? 0) > 0 && (
        <div className="flex shrink-0 flex-wrap gap-1" role="group" aria-label="건수 배지">
          {def.badges!.map((b) => (
            <button key={b.id} className={`btn ${badge.id === b.id ? "btn-primary" : ""}`} aria-pressed={badge.id === b.id} onClick={() => press(b.id)}>
              {b.label} <b>{res?.badges[b.id] ?? "-"}</b>
            </button>
          ))}
        </div>
      )}

      {err && <div className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger" role="alert">{err}</div>}

      {head && (
        <div className="flex shrink-0 flex-wrap gap-x-5 gap-y-0.5 text-ink-2" aria-label="조회 요약">
          <span>Today {String(head.today ?? "")}</span>
          <span>납품예정일 {String(head.range_from ?? "")} ~ {String(head.range_to ?? "")}</span>
          <span>호기 {units.length}개</span>
          <span className="flex-1" />
          <span>예상 일정 계산 {head.forecast_at ? String(head.forecast_at).replace("T", " ").slice(0, 16) : "-"}</span>
          <span>납기 판정 {head.judged_at ? String(head.judged_at).replace("T", " ").slice(0, 16) : "-"}</span>
        </div>
      )}
      <Legend />

      <div ref={scroller} className="sheet-scroll min-h-[200px] flex-1" role="region" aria-label="납기·출하 일정">
        <div style={{ width: LEFT_W + tlW, minWidth: "100%" }}>
          <div className="sticky top-0 z-[5] flex" style={{ height: HEAD_H * 2 }}>
            <div className="sticky left-0 z-[6] flex shrink-0 items-end border-b border-r border-line bg-head font-semibold" style={{ width: LEFT_W, height: HEAD_H * 2 }}>
              {COLS.map((c) => <div key={c.key} className="shrink-0 truncate px-1.5 pb-0.5" style={{ width: c.w, textAlign: c.num ? "right" : "left" }}>{labelOf(c.key)}</div>)}
            </div>
            <div className="relative shrink-0 border-b border-line bg-head" style={{ width: tlW, height: HEAD_H * 2 }}>
              <SegRow segs={hdr.top} axis={axis} y={0} strong />
              <SegRow segs={hdr.bottom} axis={axis} y={hdr.top.length ? HEAD_H : HEAD_H / 2} />
            </div>
          </div>
          <div className="relative">
            {units.map((u) => {
              const id = u.unit_seq as number;
              const on = sel === id;
              return (
                <div key={id} className={`flex border-b border-line-soft ${on ? "bg-accent-soft" : "hover:bg-[#f7f8f9]"}`} style={{ height: ROW_H }}
                  onClick={() => setSel(id)} onDoubleClick={() => void jump("open_unit", u)}>
                  <div className="sticky left-0 z-[2] flex shrink-0 items-center border-r border-line-soft" style={{ width: LEFT_W, background: on ? "var(--color-accent-soft)" : "var(--color-panel)" }}
                    title="두 번 누르면 호기 상세">
                    {COLS.map((c) => cell(u, c))}
                  </div>
                  <div className="relative shrink-0" style={{ width: tlW, height: ROW_H }}>
                    <RowMarks m={marks.get(id)} axis={axis} labels={showLabels} onBar={(b) => void jump("open_task", b)} />
                  </div>
                </div>
              );
            })}
            {res && parseDay(today) >= axis.start && parseDay(today) <= axis.end && (
              <div className="pointer-events-none absolute top-0 z-[1] w-px bg-danger" style={{ left: LEFT_W + xOfDay(axis, parseDay(today)) + axis.px / 2, height: "100%" }} title={`Today ${today}`} />
            )}
            {res && units.length === 0 && <div className="p-4 text-ink-2">조회된 호기가 없습니다.</div>}
            {!res && !err && <div className="p-4 text-ink-2">불러오는 중...</div>}
          </div>
        </div>
      </div>
    </div>
  );
}

function Legend() {
  const sw = (bg: string, t: string) => <span className="inline-flex items-center gap-1"><span className="inline-block h-2.5 w-4" style={{ background: bg, border: "1px solid #8d939a" }} />{t}</span>;
  const gl = (g: string, c: string, t: string) => <span className="inline-flex items-center gap-1"><span style={{ color: c }}>{g}</span>{t}</span>;
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 text-[11px] text-ink-2" aria-label="범례">
      {sw("#8d939a33", "계획")}{sw(HATCH("#8d939a"), "예상")}{gl("▼", "#4a4f55", "납기")}{gl("▽", "#a9afb5", "최초 납기")}{gl("◆", "#c77700", "예상 출하(주의 노랑·위험 주황·지연 빨강)")}
      {gl("▣", "#2c6fbb", "게이트")}{gl("✔", "#2e8b57", "납품")}<span className="inline-flex items-center gap-1"><span className="inline-block h-3 w-px bg-danger" />오늘</span>
    </div>
  );
}

function SegRow({ segs, axis, y, strong }: { segs: { from: number; to: number; label: string }[]; axis: Axis; y: number; strong?: boolean }) {
  return <>{segs.map((s, i) => (
    <div key={i} className="absolute overflow-hidden whitespace-nowrap border-r border-line-soft px-0.5 text-center text-[11px]"
      style={{ left: xOfDay(axis, s.from), width: (s.to - s.from) * axis.px, top: y, height: HEAD_H, lineHeight: `${HEAD_H - 1}px`, fontWeight: strong ? 600 : 400 }}>{(s.to - s.from) * axis.px >= 14 ? s.label : ""}</div>
  ))}</>;
}

/** 한 호기의 막대와 표식. 위쪽 줄에 계획·예상 막대, 아래쪽 줄에 표식(날짜 위치의 가운데). */
function RowMarks({ m, axis, labels, onBar }: { m: UnitMarks | undefined; axis: Axis; labels: boolean; onBar: (b: TlRow) => void }) {
  if (!m) return null;
  const mark = (r: TlRow | null, glyph: string, color: string, key: string, text?: string, dy = 0) => {
    if (!r?.at) return null;
    const x = xOfDay(axis, parseDay(r.at)) + axis.px / 2;
    if (x < 0 || x > axisWidth(axis)) return null;
    return (
      <div key={key} className="absolute whitespace-nowrap text-[11px] leading-[14px]" style={{ left: x - 5, top: 22 + dy, color }} title={`${r.label ?? ""} (${r.at})${r.state ? ` · ${r.state}` : ""}`}>
        <span style={{ display: "inline-block", width: 10, textAlign: "center" }}>{glyph}</span>{labels && text ? <span className="ml-0.5 text-[10px]">{text}</span> : null}
      </div>
    );
  };
  return (
    <>
      {m.bars.map((b, i) => {
        const col = toneColor(b.tone);
        const plan = b.plan_from && b.plan_to ? barRect(axis, b.plan_from, b.plan_to) : null;
        const fc = b.fc_from && b.fc_to ? barRect(axis, b.fc_from, b.fc_to) : null;
        const press = (e: React.MouseEvent) => { e.stopPropagation(); onBar(b); };
        return (
          <div key={`bar${i}`}>
            {plan && <div className="absolute cursor-pointer" style={{ left: plan.x, width: plan.w, top: 3, height: 8, background: `${col}55`, border: `1px solid ${col}`, borderRadius: b.is_milestone ? 4 : 0 }}
              title={`${b.label ?? "작업"} 계획 ${b.plan_from} ~ ${b.plan_to}`} role="button" onClick={press} onDoubleClick={(e) => e.stopPropagation()} />}
            {fc && <div className="absolute cursor-pointer" style={{ left: fc.x, width: fc.w, top: 12, height: 8, background: HATCH(col), border: `1px solid ${col}` }}
              title={`${b.label ?? "작업"} 예상 ${b.fc_from} ~ ${b.fc_to}`} role="button" onClick={press} onDoubleClick={(e) => e.stopPropagation()} />}
          </div>
        );
      })}
      {mark(m.origDue, "▽", "#a9afb5", "orig")}
      {mark(m.due, "▼", "#4a4f55", "due", m.due?.label ?? undefined, 0)}
      {mark(m.forecast, "◆", toneColor(m.forecast?.tone), "fc", m.forecast?.label ?? undefined, 0)}
      {m.gates.map((g, i) => mark(g, "▣", GATE_COLOR[String(g.state ?? "")] ?? "#2c6fbb", `g${i}`, g.label ?? undefined, 0))}
      {mark(m.deliv, "✔", "#2e8b57", "deliv", m.deliv?.label ?? undefined, 0)}
    </>
  );
}
