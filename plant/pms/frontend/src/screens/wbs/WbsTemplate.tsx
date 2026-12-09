// 02-15 템플릿 편집: 02-06과 같은 부품(표 + 간트)인데 날짜 대신 템플릿 시작일을 0일로 둔 상대 일수를 쓴다 (설계서 02 5.5절, 백엔드 `pj/screens/s0215.py`).
// 편집 잠금은 없다(작성중 버전 하나를 SYSADMIN·PMO가 고친다). 저장은 표 전체와 선행관계 전체를 `save`로 보낸다.
import { ApiError, loadCodes, post, useDialogs, useShell, type ActionResponse, type CodeItem, type CustomScreenProps, type Json, type QueryResponse } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { depLines, ganttBars } from "../../logic/ganttRows";
import { axisFor, axisWidth, fmtDay, headerRows, parseDay, type Scale, type Seg } from "../../logic/timeline";
import {
  MAX_DEPTH, TEMPLATE_ROOT, addAfter, blankRow, buildTemplateInput, dropDepsOf, errColumn, fromTemplateDeps, fromTemplateRows, hasChildren, indent, indexOfKey, isDirty, mapSaveErrors,
  moveSibling, outdent, parsePredText, patchRow, predText, removeSubtree, replaceDeps, rollUp, subtreeEnd, templateSpan, visibleIndexes,
  type Dep, type RowErr, type WRow,
} from "../../logic/wbs";
import { jumpRequest } from "../../logic/target";
import { SelectEditor, TextEditor, type Opt } from "./CellEditors";
import { HEAD_H, ROW_H, WbsChart } from "./WbsChart";

// 간트 눈금은 실제 달력이 아니라 일수라서 월요일인 날을 0일로 삼아 가짜 날짜를 붙인다(주 눈금이 0~6일로 나뉜다).
const BASE = parseDay("2001-01-01");
const dayStr = (n: number) => fmtDay(BASE + n);

type Kind = "text" | "type" | "flag" | "proc" | "int" | "pred" | "check" | "rule" | "deliv" | "ro";
interface Col { name: string; label: string; w: number; kind: Kind; num?: boolean }
const COLS: Col[] = [
  { name: "disp_id", label: "ID", w: 46, kind: "ro", num: true },
  { name: "task_name", label: "작업명", w: 260, kind: "text" },
  { name: "task_type_cd", label: "작업유형", w: 80, kind: "type" },
  { name: "task_flag_cd", label: "작업종류", w: 70, kind: "flag" },
  { name: "proc_cd", label: "종류", w: 70, kind: "proc" },
  { name: "plan_days", label: "기간", w: 56, kind: "int", num: true },
  { name: "offset_days", label: "시작 오프셋", w: 80, kind: "int", num: true },
  { name: "pred_text", label: "선행작업", w: 90, kind: "pred" },
  { name: "is_milestone", label: "마일스톤", w: 64, kind: "check" },
  { name: "unit_expand_yn", label: "호기 펼침", w: 70, kind: "check" },
  { name: "approver_rule", label: "기본 승인자", w: 84, kind: "rule" },
  { name: "deliv_kind_name", label: "지정 산출물 종류", w: 120, kind: "deliv" },
  { name: "has_guide", label: "가이드", w: 56, kind: "ro" },
];
const RULES: Opt[] = ["PM", "PL", "부서장"].map((v) => ({ value: v, label: v }));
const YELLOW = "#fff3b0";
const LEAF_ONLY = new Set<Kind>(["int", "pred", "check"]);

export function WbsTemplate({ def, apiPrefix, docId, openCond, openKey }: CustomScreenProps) {
  const { notify, confirm } = useDialogs();
  const shell = useShell();
  const [head, setHead] = useState<Json | null>(null);
  const [rows, setRows] = useState<WRow[]>([]);
  const [deps, setDeps] = useState<Dep[]>([]);
  const orig = useRef<{ rows: WRow[]; deps: Dep[]; map: Map<string, Json>; name: string }>({ rows: [], deps: [], map: new Map(), name: "" });
  const [name, setName] = useState("");
  const [sel, setSel] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [scale, setScale] = useState<Scale>("주");
  const [cell, setCell] = useState<{ key: string; col: string } | null>(null);
  const [errs, setErrs] = useState<{ byRow: Map<string, RowErr[]>; general: string[] }>({ byRow: new Map(), general: [] });
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [codes, setCodes] = useState<Record<string, CodeItem[]>>({});
  const tmplSeq = (openKey?.tmpl_seq ?? openCond?.tmpl_seq) as number | string | undefined;

  useEffect(() => { for (const m of ["2004", "2005", "2006"]) void loadCodes(m).then((c) => setCodes((x) => ({ ...x, [m]: c }))).catch(() => undefined); }, []);

  const load = useCallback(async (seq: number | string) => {
    setBusy(true); setMsg("");
    try {
      const r = await post<QueryResponse>(`${apiPrefix}/query`, { cond: { tmpl_seq: seq }, key: { tmpl_seq: seq } });
      const h = r.head ?? {};
      const rs = fromTemplateRows(r.sheets?.tasks?.rows ?? [], !!h.can_edit);
      const ds = fromTemplateDeps(r.sheets?.deps?.rows ?? []);
      orig.current = { rows: rs, deps: ds, map: new Map(rs.map((x) => [x.key, x.v])), name: String(h.tmpl_name ?? "") };
      setHead(h); setRows(rs); setDeps(ds); setName(String(h.tmpl_name ?? "")); setErrs({ byRow: new Map(), general: [] }); setCell(null);
    } catch (e) { setMsg(e instanceof ApiError ? e.message : "조회하지 못했습니다."); }
    finally { setBusy(false); }
  }, [apiPrefix]);

  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; if (tmplSeq) void load(tmplSeq); else setMsg("템플릿 관리(02-14)에서 행을 열어 주세요."); } }, [tmplSeq, load]);

  const canEdit = !!head?.can_edit;
  const dirty = canEdit && (isDirty(rows, deps, orig.current.rows, orig.current.deps) || name !== orig.current.name);
  useEffect(() => { shell.setDirty(docId, dirty); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [dirty, docId]);

  const commit = useCallback((nr: WRow[], nd: Dep[]) => { setRows(rollUp(nr)); setDeps(nd); }, []);
  const typeCode = (n: string) => (codes["2004"] ?? []).find((c) => c.name === n)?.code ?? null;
  const list = (k: string) => (codes[k] ?? []).filter((c) => !(c.use_yn === false || c.use_yn === "N"));

  const optionsFor = (kind: Kind): Opt[] => {
    switch (kind) {
      case "type": return list("2004").filter((c) => c.name !== "PROJECT").map((c) => ({ value: c.code, label: c.name }));
      case "flag": return list("2005").map((c) => ({ value: c.code, label: c.name }));
      case "proc": return list("2006").map((c) => ({ value: c.code, label: c.name }));
      case "rule": return RULES;
      case "deliv": return (((head?.options as Json | undefined)?.deliv_kinds ?? []) as Json[]).map((k) => ({ value: String(k.kind_seq), label: String(k.kind_name) }));
      default: return [];
    }
  };

  function applyCell(key: string, c: Col, raw: unknown) {
    const r = rows.find((x) => x.key === key);
    if (!r) return;
    let patch: Json | null = null, nd = deps;
    switch (c.kind) {
      case "text": patch = { task_name: String(raw ?? "").trim() }; break;
      case "type": { const x = list("2004").find((y) => y.code === raw); if (x) patch = { task_type_cd: x.code, task_type: x.name }; break; }
      case "flag": { const x = list("2005").find((y) => y.code === raw); patch = { task_flag_cd: x?.code ?? null, task_flag: x?.name ?? null }; break; }
      case "proc": { const x = list("2006").find((y) => y.code === raw); patch = { proc_cd: x?.code ?? null, proc: x?.name ?? null }; break; }
      case "int": {
        const n = raw === "" ? null : Number(raw);
        if (n !== null && (!Number.isInteger(n) || n < 0)) { notify("0 이상의 정수를 넣으세요.", "error"); return; }
        patch = { [c.name]: n, ...(c.name === "plan_days" && n === 0 ? { is_milestone: true } : {}) }; break;
      }
      case "check": patch = { [c.name]: !!raw, ...(c.name === "is_milestone" && raw ? { plan_days: 0 } : {}) }; break;
      case "rule": patch = { approver_rule: raw || null }; break;
      case "deliv": { const k = optionsFor("deliv").find((o) => o.value === raw); patch = { deliv_kind_seq: raw ? Number(raw) : null, deliv_kind_name: k?.label ?? null }; break; }
      case "pred": {
        const p = parsePredText(String(raw ?? ""), rows, key, 0);
        if (!p.ok) { notify(p.error, "error"); return; }
        nd = replaceDeps(deps, key, p.preds); break;
      }
      default: return;
    }
    commit(patch ? patchRow(rows, key, patch, orig.current.map) : rows, nd);
  }

  function applyStage(key: string, seq: string) {
    const st = (((head?.options as Json | undefined)?.stages ?? []) as Json[]).find((s) => String(s.stage_seq) === seq);
    if (st) commit(patchRow(rows, key, { stage_seq: st.stage_seq, task_name: st.stage_name }, orig.current.map), deps);
  }

  const editableCell = (c: Col, _r: WRow, i: number) => canEdit && i > 0 && c.kind !== "ro" && !(LEAF_ONLY.has(c.kind) && hasChildren(rows, i)) && !(c.kind === "deliv" && hasChildren(rows, i));

  function addRow() {
    const r = addAfter(rows, sel && sel !== TEMPLATE_ROOT ? sel : null, (d) => blankRow(d, typeCode(d === 1 ? "STAGE" : "TASK"), d === 1 ? "STAGE" : "TASK"));
    commit(r.rows, deps); setSel(r.key); setCell({ key: r.key, col: "task_name" });
  }
  const structural = (fn: typeof indent) => { if (!sel) { notify("행을 먼저 고르세요.", "error"); return; } const r = fn(rows, sel); if (r.error) notify(r.error, "error"); else commit(r.rows, deps); };
  const move = (dir: -1 | 1) => { if (!sel) { notify("행을 먼저 고르세요.", "error"); return; } const r = moveSibling(rows, sel, dir); if (r.error) notify(r.error, "error"); else commit(r.rows, deps); };
  async function del() {
    const i = indexOfKey(rows, sel);
    if (i <= 0) { notify("삭제할 행을 먼저 고르세요.", "error"); return; }
    if (!(await confirm(`선택한 행과 하위 ${subtreeEnd(rows, i) - i}행을 삭제합니다.`, { ok: "삭제", danger: true }))) return;
    const r = removeSubtree(rows, sel);
    commit(r.rows, dropDepsOf(deps, new Set(r.removed))); setSel("");
  }
  async function reset() {
    if (!(await confirm("저장하지 않은 바꿈을 버리고 마지막 저장 상태로 되돌립니다.", { ok: "초기화", danger: true }))) return;
    setRows(orig.current.rows); setDeps(orig.current.deps); setName(orig.current.name); setErrs({ byRow: new Map(), general: [] });
  }

  async function save() {
    if (!tmplSeq) return;
    const input = buildTemplateInput(rows, deps);
    setBusy(true); setErrs({ byRow: new Map(), general: [] }); setMsg("");
    try {
      const res = await post<{ message?: string }>(`${apiPrefix}/save`, {
        head: { tmpl_seq: tmplSeq, tmpl_name: name, type_seq: head?.type_seq, description: head?.description }, sheets: { tasks: input.rows, deps: input.deps },
      });
      notify(res.message ?? "저장했습니다.");
      await load(tmplSeq);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        const m = mapSaveErrors(e.errors, input.keys);
        const cyc = e.body.cycle_ids as unknown;
        if (Array.isArray(cyc) && cyc.length) m.general.unshift(`선행작업이 순환합니다: ${cyc.join(" → ")}`);
        setErrs(m); setMsg(e.message);
      } else setMsg(e instanceof ApiError ? e.message : "저장하지 못했습니다.");
    } finally { setBusy(false); }
  }

  async function check() {
    if (!tmplSeq) return;
    try { const r = await post<ActionResponse>(`${apiPrefix}/actions/check`, { key: { tmpl_seq: tmplSeq } }); notify(r.message ?? "점검했습니다."); await load(tmplSeq); }
    catch (e) { notify(e instanceof ApiError ? e.message : "점검하지 못했습니다.", "error"); }
  }
  async function newVersion() {
    if (!tmplSeq) return;
    try {
      const r = await post<ActionResponse>(`${apiPrefix}/actions/edit_new_version`, { key: { tmpl_seq: tmplSeq } });
      if (r.message) notify(r.message);
      if (r.open) shell.openScreen(jumpRequest({ program_id: r.open.program_id, key: r.open.key }));
    } catch (e) { notify(e instanceof ApiError ? e.message : "새 버전을 만들지 못했습니다.", "error"); }
  }

  // ---------------------------------------------------------------- 간트 (상대 일수를 가짜 날짜로)
  const idxs = useMemo(() => visibleIndexes(rows, collapsed, null).filter((i) => i > 0), [rows, collapsed]);
  const span = useMemo(() => templateSpan(rows, deps), [rows, deps]);
  const gRows = useMemo(() => rows.map((r) => {
    const s = span.get(r.key);
    return s ? { ...r, v: { ...r.v, plan_from: dayStr(s[0]), plan_to: dayStr(s[1]), is_milestone: !!r.v.is_milestone || s[0] === s[1] && Number(r.v.plan_days) === 0 } } : { ...r, v: { ...r.v, plan_from: null, plan_to: null } };
  }), [rows, span]);
  const sc: Scale = scale === "일" ? "일" : "주";
  const axis = useMemo(() => {
    const ds: unknown[] = [dayStr(0)];
    for (const s of span.values()) ds.push(dayStr(s[0]), dayStr(s[1]));
    const a = axisFor(ds, sc, dayStr(0), 0);
    return { ...a, start: BASE };
  }, [span, sc]);
  const hdr = useMemo(() => headerRows(axis, sc), [axis, sc]);
  const bars = useMemo(() => ganttBars(gRows, idxs, axis, false), [gRows, idxs, axis]);
  const lines = useMemo(() => depLines(deps, idxs, gRows, bars, ROW_H, false), [deps, idxs, gRows, bars]);
  const rowKeys = idxs.map((i) => rows[i]!.key);
  const offsetLabel = (s: Seg) => (s.to - s.from === 1 ? String(s.from - BASE) : `${Math.floor((s.from - BASE) / 7) + 1}주`);
  const tableW = COLS.reduce((a, c) => a + c.w, 0);
  const noDim = useMemo(() => new Set<string>(), []);

  const leftRef = useRef<HTMLDivElement>(null);
  const rightRef = useRef<HTMLDivElement>(null);
  const sync = (from: "l" | "r") => { const a = from === "l" ? leftRef.current : rightRef.current, b = from === "l" ? rightRef.current : leftRef.current; if (a && b && a.scrollTop !== b.scrollTop) b.scrollTop = a.scrollTop; };

  const cellText = (c: Col, r: WRow, i: number): string => {
    const v = r.v;
    switch (c.name) {
      case "disp_id": return String(i);
      case "task_type_cd": return String(v.task_type ?? "");
      case "task_flag_cd": return String(v.task_flag ?? "");
      case "proc_cd": return String(v.proc ?? "");
      case "pred_text": return predText(rows, deps, r.key, 0);
      case "has_guide": return v.has_guide ? "있음" : "";
      case "is_milestone": case "unit_expand_yn": return v[c.name] ? "✓" : "";
      case "deliv_kind_name": return String(v.deliv_kind_name ?? "");
      default: return v[c.name] == null ? "" : String(v[c.name]);
    }
  };
  const isDirtyCell = (c: Col, r: WRow) => (c.name === "pred_text" ? predText(rows, deps, r.key, 0) !== (r.isNew ? "" : predText(orig.current.rows, orig.current.deps, r.key, 0)) : r.isNew && c.name === "task_name" || r.dirty.includes(c.name === "deliv_kind_name" ? "deliv_kind_seq" : c.name));
  const cellErr = (key: string, col: string) => errs.byRow.get(key)?.filter((e) => errColumn(e.field) === col).map((e) => e.message).join(" ");

  const renderCell = (c: Col, r: WRow, i: number): ReactNode => {
    const can = editableCell(c, r, i);
    const isEdit = can && cell?.key === r.key && cell.col === c.name;
    const text = cellText(c, r, i);
    if (c.kind === "check") return <input type="checkbox" checked={!!r.v[c.name]} disabled={!can} aria-label={c.label} onClick={(e) => e.stopPropagation()} onChange={(e) => applyCell(r.key, c, e.target.checked)} />;
    if (c.name === "task_name") {
      const caret = hasChildren(rows, i)
        ? <button className="mr-1 w-3 shrink-0 text-ink-2" aria-label={collapsed.has(r.key) ? "펴기" : "접기"} onClick={(e) => { e.stopPropagation(); setCollapsed((s) => { const n = new Set(s); if (n.has(r.key)) n.delete(r.key); else n.add(r.key); return n; }); }}>{collapsed.has(r.key) ? "▸" : "▾"}</button>
        : <span className="mr-1 inline-block w-3 shrink-0" />;
      const pad = (r.depth - 1) * 14;
      if (isEdit) {
        return <div className="flex items-center" style={{ paddingLeft: pad }}>{caret}{r.v.task_type === "STAGE"
          ? <SelectEditor value={String(r.v.stage_seq ?? "")} opts={(((head?.options as Json | undefined)?.stages ?? []) as Json[]).map((s) => ({ value: String(s.stage_seq), label: String(s.stage_name) }))} onCommit={(v) => { applyStage(r.key, v); setCell(null); }} onCancel={() => setCell(null)} />
          : <TextEditor value={String(r.v.task_name ?? "")} kind="text" onCommit={(v) => { applyCell(r.key, c, v); setCell(null); }} onCancel={() => setCell(null)} />}</div>;
      }
      return <div className="flex items-center" style={{ paddingLeft: pad, fontWeight: hasChildren(rows, i) ? 600 : 400 }}>{caret}<span className="truncate">{text || (can ? "작업을 입력하세요." : "")}</span></div>;
    }
    if (isEdit) {
      if (["type", "flag", "proc", "rule", "deliv"].includes(c.kind)) {
        const cur = c.kind === "type" ? r.v.task_type_cd : c.kind === "flag" ? r.v.task_flag_cd : c.kind === "proc" ? r.v.proc_cd : c.kind === "rule" ? r.v.approver_rule : r.v.deliv_kind_seq;
        return <SelectEditor value={cur == null ? "" : String(cur)} opts={optionsFor(c.kind)} blank={c.kind !== "type"} onCommit={(v) => { applyCell(r.key, c, v); setCell(null); }} onCancel={() => setCell(null)} />;
      }
      return <TextEditor value={c.kind === "pred" ? predText(rows, deps, r.key, 0) : r.v[c.name] == null ? "" : String(r.v[c.name])} kind={c.kind === "int" ? "int" : "text"} onCommit={(v) => { applyCell(r.key, c, v); setCell(null); }} onCancel={() => setCell(null)} />;
    }
    return <span className="truncate">{text}</span>;
  };

  const checkItems = ((head?.check_items ?? []) as Json[]);
  const btn = (label: string, onClick: () => void, o?: { disabled?: boolean; primary?: boolean }) => <button className={`btn ${o?.primary ? "btn-primary" : ""}`} disabled={busy || o?.disabled} onClick={onClick}>{label}</button>;

  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 p-2" onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); void save(); } }}>
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="템플릿 툴바">
        {btn("조회", () => tmplSeq && void load(tmplSeq), { primary: true })}
        <span className="btn-sep" />
        {btn("저장", () => void save(), { disabled: !canEdit })}
        {btn("추가", addRow, { disabled: !canEdit })}
        {btn("삭제", () => void del(), { disabled: !canEdit })}
        {btn("내리기", () => structural(indent), { disabled: !canEdit })}
        {btn("올리기", () => structural(outdent), { disabled: !canEdit })}
        {btn("아래로", () => move(1), { disabled: !canEdit })}
        {btn("위로", () => move(-1), { disabled: !canEdit })}
        {btn("초기화", () => void reset(), { disabled: !canEdit || !dirty })}
        <span className="btn-sep" />
        {btn("점검", () => void check(), { disabled: !head })}
        {head?.can_new_version ? btn("고치기", () => void newVersion()) : null}
        <span className="btn-sep" />
        <span className="text-ink-2">눈금</span>
        {(["일", "주"] as Scale[]).map((s) => <button key={s} className={`btn ${s === sc ? "btn-primary" : ""}`} aria-pressed={s === sc} onClick={() => setScale(s)}>{s}</button>)}
        <span className="flex-1" />
        {busy && <span className="text-ink-2">처리 중...</span>}
      </div>

      {head && (
        <div className="panel flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 p-2">
          <label className="flex items-center gap-1.5"><span className="lbl req">템플릿명</span>
            <input className="inp" style={{ width: 240 }} aria-label="템플릿명" value={name} readOnly={!canEdit} onChange={(e) => setName(e.target.value)} /></label>
          <span className="text-ink-2">버전 {String(head.ver ?? "")}</span>
          <span className="text-ink-2">상태 {String(head.status ?? "")}</span>
          <span className="text-ink-2">작업 {String(head.task_count ?? 0)}행 · 호기 펼침 {String(head.expand_count ?? 0)}행</span>
          {!canEdit && head.edit_reason ? <span className="text-danger">{String(head.edit_reason)}</span> : null}
        </div>
      )}
      {(msg || errs.general.length > 0 || errs.byRow.size > 0) && (
        <div className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger" role="alert">
          {msg && <div>{msg}</div>}
          {errs.general.map((m, n) => <div key={n}>{m}</div>)}
          {[...errs.byRow.entries()].map(([k, es]) => <div key={k}>ID {indexOfKey(rows, k)}: {es.map((e) => e.message).join(" ")}</div>)}
        </div>
      )}
      {checkItems.length > 0 && (
        <details className="shrink-0 border border-line bg-warn-soft px-2 py-1">
          <summary className="cursor-pointer">점검 결과 {checkItems.length}건</summary>
          {checkItems.map((c, n) => <div key={n}><b>{String(c.level)}</b> {String(c.message)}</div>)}
        </details>
      )}

      <div className="flex min-h-[240px] flex-1 border border-line bg-panel" role="region" aria-label="템플릿 표와 간트">
        <div ref={leftRef} className="shrink-0 overflow-x-auto overflow-y-hidden" style={{ width: 640 }} onScroll={() => sync("l")}
          onWheel={(e) => { if (rightRef.current && !e.shiftKey) rightRef.current.scrollTop += e.deltaY; }}>
          <div style={{ width: tableW, minWidth: "100%" }}>
            <div className="sticky top-0 z-[5] flex border-b border-line bg-head font-semibold" style={{ height: HEAD_H * 2 }}>
              {COLS.map((c) => <div key={c.name} className="flex shrink-0 items-end truncate border-r border-line-soft px-1.5 pb-0.5" style={{ width: c.w, justifyContent: c.num ? "flex-end" : "flex-start" }}>{c.label}</div>)}
            </div>
            {idxs.map((i) => {
              const r = rows[i]!;
              return (
                <div key={r.key} className={`flex border-b border-line-soft ${sel === r.key ? "bg-accent-soft" : "hover:bg-[#f7f8f9]"}`} style={{ height: ROW_H, outline: errs.byRow.has(r.key) ? "1px solid var(--color-danger)" : undefined, outlineOffset: -1 }} onClick={() => setSel(r.key)}>
                  {COLS.map((c) => {
                    const ce = cellErr(r.key, c.name);
                    const can = editableCell(c, r, i);
                    return (
                      <div key={c.name} className="flex shrink-0 items-center overflow-hidden border-r border-line-soft px-1.5" title={ce || undefined}
                        style={{ width: c.w, justifyContent: c.num ? "flex-end" : "flex-start", background: ce ? "var(--color-danger-soft)" : isDirtyCell(c, r) ? YELLOW : canEdit && c.kind !== "ro" && !can ? "var(--color-ro)" : undefined, cursor: can ? "text" : "default" }}
                        onClick={() => { if (can && c.kind !== "check") setCell({ key: r.key, col: c.name }); }}>
                        {renderCell(c, r, i)}
                      </div>
                    );
                  })}
                </div>
              );
            })}
            <div style={{ height: 24 }} />
            {head && idxs.length === 0 && <div className="p-4 text-ink-2">작업이 없습니다. {canEdit ? "[추가]로 STAGE부터 넣으세요." : ""}</div>}
          </div>
        </div>
        <div className="w-[5px] shrink-0 bg-line-soft" aria-hidden />
        <div ref={rightRef} className="min-w-0 flex-1 overflow-auto" onScroll={() => sync("r")}>
          <WbsChart axis={axis} top={[]} bottom={hdr.bottom} width={axisWidth(axis)} bars={bars} lines={lines} rowKeys={rowKeys} dim={noDim} selected={sel}
            today={null} gates={[]} dues={[]} onSelect={setSel} offsetLabel={offsetLabel} />
          <div style={{ height: 24 }} />
        </div>
      </div>
      <div className="shrink-0 text-ink-2">깊이는 {MAX_DEPTH}단까지입니다. 간트의 눈금은 템플릿 시작일을 0일로 센 일수입니다. {def.name}</div>
    </div>
  );
}
