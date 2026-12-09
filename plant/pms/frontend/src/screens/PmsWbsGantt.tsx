// 02-06 작업(WBS·간트): 왼쪽 표(Table View) + 오른쪽 간트(Gantt View) (설계서 02 5.3절). 02-15 템플릿 편집도 같은 부품이다(WbsTemplate.tsx).
// 자료의 모양과 저장 입력은 백엔드 `pj/screens/s0206.py`·`pj/edit.py`·`pj/lock.py` 머리 주석이 정답이다.
// 계산(트리·선행 글·날짜 규칙·저장 입력)은 logic/wbs*.ts, 막대 위치는 logic/ganttRows.ts에 있다. 이 파일은 상태와 화면만 맡는다.
import {
  ApiError, Modal, loadCodes, post, resolveDefaults, useAuth, useDialogs, useShell,
  type ActionResponse, type CodeItem, type CustomScreenProps, type Json, type JumpResponse, type QueryResponse,
} from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { asJsonList, mainAssigneeName, type Assignee, type TeamMember } from "../logic/assignees";
import { depLines, ganttBars } from "../logic/ganttRows";
import { SCALES, axisFor, axisWidth, headerRows, parseDay, type Scale } from "../logic/timeline";
import {
  MAX_DEPTH, addAfter, autoSchedule, blankRow, buildSaveInput, dropDepsOf, editDates, fromServerDeps, fromServerRows, hasChildren, indexOfKey, indent, isDirty, mapSaveErrors,
  moveSibling, outdent, parsePredText, patchRow, predText, removeSubtree, replaceDeps, rollUp, subtreeEnd, visibleIndexes, errColumn,
  type Dep, type RowErr, type WRow,
} from "../logic/wbs";
import { DEFAULT_VISIBLE, buildColumns, cellText, dirtyFieldOf, isEditable, type ColCfg } from "../logic/wbsColumns";
import { CondBar } from "./CondBar";
import { AssigneeDialog } from "./wbs/AssigneeDialog";
import { SelectEditor, TextEditor, type Opt } from "./wbs/CellEditors";
import { HEAD_H, ROW_H, WbsChart, type DueMarker, type Marker } from "./wbs/WbsChart";
import { WbsTemplate } from "./wbs/WbsTemplate";
import { useExcel } from "./useExcel";

export default function PmsWbsGantt(props: CustomScreenProps) {
  // 02-15 템플릿 편집은 편집 잠금과 날짜가 없는 상대 일수 표라 따로 둔다.
  return props.def.program_id === "02-15" ? <WbsTemplate {...props} /> : <TaskEditor {...props} />;
}

const COL_KEY = "pms.wbs.cols";
const YELLOW = "#fff3b0";
const newSessionId = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `s${Date.now()}${Math.random().toString(16).slice(2)}`);

type View = "both" | "table" | "gantt";

function TaskEditor({ def, apiPrefix, docId, auth, openCond, fixedCond }: CustomScreenProps) {
  const { user } = useAuth();
  const shell = useShell();
  const { notify, confirm } = useDialogs();
  const condFields = useMemo(() => def.cond ?? [], [def.cond]);
  const columns = useMemo(() => buildColumns(def.sheets?.find((s) => s.id === "tasks")?.columns ?? []), [def.sheets]);

  const [cond, setCond] = useState<Json>(() => ({ ...resolveDefaults(condFields, user), ...(openCond ?? {}), ...(fixedCond ?? {}) }));
  const [head, setHead] = useState<Json | null>(null);
  const [rows, setRows] = useState<WRow[]>([]);
  const [deps, setDeps] = useState<Dep[]>([]);
  const orig = useRef<{ rows: WRow[]; deps: Dep[]; map: Map<string, Json> }>({ rows: [], deps: [], map: new Map() });
  const [editing, setEditing] = useState(false);
  const sessionId = useRef(newSessionId());
  const savedOnce = useRef(false);
  const [sel, setSel] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [level, setLevel] = useState<number | null>(null);
  const [scale, setScale] = useState<Scale>("주");
  const [showCrit, setShowCrit] = useState(false);
  const [view, setView] = useState<View>("both");
  const [leftW, setLeftW] = useState(640);
  const [visCols, setVisCols] = useState<string[]>(() => {
    try { const s = JSON.parse(localStorage.getItem(COL_KEY) ?? "null"); if (Array.isArray(s) && s.length) return s as string[]; } catch { /* 저장된 값이 없거나 깨짐 */ }
    return DEFAULT_VISIBLE;
  });
  const [fieldDlg, setFieldDlg] = useState(false);
  const [cell, setCell] = useState<{ key: string; col: string } | null>(null);
  const [assignKey, setAssignKey] = useState("");
  const [errs, setErrs] = useState<{ byRow: Map<string, RowErr[]>; general: string[] }>({ byRow: new Map(), general: [] });
  const [saveWarn, setSaveWarn] = useState<string[]>([]);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [codes, setCodes] = useState<Record<string, CodeItem[]>>({});

  const pjt = cond.pjt_seq as number | string | undefined;
  const fixed = fixedCond ?? {};
  const excel = useExcel(apiPrefix, () => ({ ...cond, ...fixed }), "작업.xlsx");

  useEffect(() => { for (const m of ["2004", "2005", "2006"]) void loadCodes(m).then((c) => setCodes((x) => ({ ...x, [m]: c }))).catch(() => undefined); }, []);

  // ---------------------------------------------------------------- 불러오기
  const load = useCallback(async (c: Json) => {
    if (!c.pjt_seq) { setMsg("프로젝트를 먼저 고르세요."); return false; }
    setBusy(true); setMsg("");
    try {
      const r = await post<QueryResponse>(`${apiPrefix}/query`, { cond: { ...c, ...(fixedCond ?? {}) } });
      const rs = fromServerRows(r.sheets?.tasks?.rows ?? []);
      const ds = fromServerDeps(r.sheets?.deps?.rows ?? []);
      orig.current = { rows: rs, deps: ds, map: new Map(rs.map((x) => [x.key, x.v])) };
      setRows(rs); setDeps(ds); setHead(r.head); setErrs({ byRow: new Map(), general: [] }); setCell(null);
      setSel((s) => (rs.some((x) => x.key === s) ? s : ""));
      return true;
    } catch (e) { setMsg(e instanceof ApiError ? e.message : "조회하지 못했습니다."); return false; }
    finally { setBusy(false); }
  }, [apiPrefix, fixedCond]);

  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; if (cond.pjt_seq) void load(cond); } }, [cond, load]);

  const dirty = editing && isDirty(rows, deps, orig.current.rows, orig.current.deps);
  useEffect(() => { shell.setDirty(docId, dirty); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [dirty, docId]);

  const role = (head?.role ?? {}) as Json;
  const lock = (head?.lock ?? {}) as Json;
  const options = (head?.options ?? {}) as Json;
  const team = (options.team ?? []) as TeamMember[];
  const closed = !!head?.is_closed;
  const canEdit = auth.can_rw && !!role.can_edit && !closed && lock.state !== "other";
  const autoOn = !!head?.auto_schedule_yn;
  const today = (head?.today as string | undefined) ?? new Date().toISOString().slice(0, 10);

  // ---------------------------------------------------------------- 편집 잠금
  const editingRef = useRef(false); editingRef.current = editing;
  const pjtRef = useRef(pjt); pjtRef.current = pjt;
  const act = useCallback((id: string, params: Json, body: Json = {}) =>
    post<ActionResponse>(`${apiPrefix}/actions/${id}`, { key: { pjt_seq: pjtRef.current }, params: { session_id: sessionId.current, ...params }, ...body }), [apiPrefix]);

  async function startEdit(takeOver = false): Promise<void> {
    setBusy(true);
    try {
      await act("lock_acquire", { take_over: takeOver });
      savedOnce.current = false; setSaveWarn([]);
      setEditing(true);
      await load(cond); // 잠금을 잡은 시점의 최신 값으로
    } catch (e) {
      if (e instanceof ApiError && e.code === "other_window") {
        if (await confirm(e.message, { ok: "가져오기" })) { setBusy(false); return startEdit(true); }
      } else if (e instanceof ApiError) notify(e.message, "error");
    } finally { setBusy(false); }
  }

  async function endEdit() {
    if (dirty && !(await confirm("저장하지 않은 바꿈은 버려집니다. 편집을 끝낼까요?", { ok: "버리고 종료", danger: true }))) return;
    setBusy(true);
    try { await act("lock_release", { discard: !savedOnce.current }); } catch (e) { if (e instanceof ApiError) notify(e.message, "error"); }
    setEditing(false); setCell(null);
    await load(cond);
    setBusy(false);
  }

  // 1분마다 편집 신호. 잠금이 풀렸으면(시간 초과·남이 가져감) 편집을 끝내고 서버 값을 다시 읽는다.
  useEffect(() => {
    if (!editing) return;
    const t = setInterval(() => {
      void act("lock_heartbeat", {}).then(async (r) => {
        if (r.result && (r.result as Json).ok === false) {
          notify("편집 잠금이 풀렸습니다. 저장하지 않은 바꿈은 버려지고 서버 값을 다시 불러옵니다.", "error");
          setEditing(false);
          await load(cond);
        }
      }).catch(() => undefined);
    }, 60_000);
    return () => clearInterval(t);
  }, [editing, act, cond, load, notify]);

  // 화면을 닫을 때 잠금을 쥐고 있으면 놓는다(실패해도 60분 뒤 서버가 푼다).
  useEffect(() => () => { if (editingRef.current) void act("lock_release", { discard: !savedOnce.current }).catch(() => undefined); }, [act]);

  // ---------------------------------------------------------------- 편집 동작
  /** 요약 행 날짜·자동일정 미리보기를 거쳐 표를 바꾼다. */
  const commit = useCallback((nr: WRow[], nd: Dep[], schedule: boolean) => {
    let next = rollUp(nr);
    if (schedule && autoOn) next = autoSchedule(next, nd).rows;
    setRows(next); setDeps(nd);
  }, [autoOn]);

  const idx = (key: string) => indexOfKey(rows, key);
  const typeCode = (name: string) => (codes["2004"] ?? []).find((c) => c.name === name)?.code ?? null;

  function applyCell(key: string, col: ColCfg, raw: unknown) {
    const i = idx(key), r = rows[i];
    if (!r) return;
    let patch: Json | null = null;
    let nd = deps, schedule = false;
    switch (col.edit) {
      case "text": patch = { task_name: String(raw ?? "").trim() }; break;
      case "int": { const e = editDates(r.v, "plan_days", raw === "" ? null : Number(raw)); if (e.error) { notify(e.error, "error"); return; } patch = e.patch; schedule = true; break; }
      case "date": { const e = editDates(r.v, col.name as "plan_from" | "plan_to", raw); if (e.error) { notify(e.error, "error"); return; } patch = e.patch; schedule = true; break; }
      case "check": { const e = editDates(r.v, "is_milestone", !!raw); patch = e.patch; schedule = true; break; }
      case "pred": {
        const p = parsePredText(String(raw ?? ""), rows, key);
        if (!p.ok) { notify(p.error, "error"); return; }
        nd = replaceDeps(deps, key, p.preds); schedule = true; break;
      }
      case "type": { const c = (codes["2004"] ?? []).find((x) => x.code === raw); if (!c) return; patch = { task_type_cd: c.code, task_type: c.name, ...(c.name !== "STAGE" ? { stage_seq: null } : {}) }; break; }
      case "flag": { const c = (codes["2005"] ?? []).find((x) => x.code === raw); patch = { task_flag_cd: c?.code ?? null, task_flag: c?.name ?? null }; break; }
      case "proc": { const c = (codes["2006"] ?? []).find((x) => x.code === raw); patch = { proc_cd: c?.code ?? null, proc: c?.name ?? null }; break; }
      case "unit": { const u = ((options.units ?? []) as Json[]).find((x) => String(x.unit_seq) === String(raw)); patch = { unit_seq: u ? u.unit_seq : null, unit_nm: u ? u.unit_name : null }; break; }
      case "approver": { const m = team.find((x) => String(x.user_seq) === String(raw)); patch = { approver_user_seq: m ? m.user_seq : null, approver_text: m ? m.user_name : "=== PM ===" }; break; }
      case "deliv": { const k = ((options.deliv_kinds ?? []) as Json[]).find((x) => String(x.kind_seq) === String(raw)); patch = { deliv_kind_seq: k ? k.kind_seq : null, deliv_kind_name: k ? k.kind_name : null }; break; }
      default: return;
    }
    let nr = rows;
    if (patch) nr = patchRow(rows, key, patch, orig.current.map);
    commit(nr, nd, schedule);
  }

  /** STAGE 행의 이름은 표준 STAGE 목록에서 고른다(stage_seq + 이름). */
  function applyStage(key: string, stageSeq: string) {
    const st = ((options.stages ?? []) as Json[]).find((s) => String(s.stage_seq) === stageSeq);
    if (!st) return;
    commit(patchRow(rows, key, { stage_seq: st.stage_seq, task_name: st.stage_name }, orig.current.map), deps, false);
  }

  function addRow() {
    const r = addAfter(rows, sel || null, (depth) => blankRow(depth, typeCode(depth === 1 ? "STAGE" : "TASK"), depth === 1 ? "STAGE" : "TASK"));
    commit(r.rows, deps, false); setSel(r.key); setCell({ key: r.key, col: "task_name" });
  }
  const structural = (fn: typeof indent | typeof outdent) => {
    if (!sel) { notify("행을 먼저 고르세요.", "error"); return; }
    const r = fn(rows, sel);
    if (r.error) { notify(r.error, "error"); return; }
    commit(r.rows, deps, false);
  };
  const move = (dir: -1 | 1) => {
    if (!sel) { notify("행을 먼저 고르세요.", "error"); return; }
    const r = moveSibling(rows, sel, dir);
    if (r.error) { notify(r.error, "error"); return; }
    commit(r.rows, deps, false);
  };

  async function deleteRow() {
    const i = idx(sel);
    if (i <= 0) { notify("삭제할 행을 먼저 고르세요. (PROJECT 행은 지울 수 없습니다)", "error"); return; }
    const sub = rows.slice(i, subtreeEnd(rows, i));
    const existing = sub.filter((r) => !r.isNew).map((r) => ({ task_key: r.key }));
    setBusy(true);
    try {
      let warn = "";
      if (existing.length) {
        const res = await act("check_delete", {}, { rows: existing });
        const result = (res.result ?? {}) as Json;
        if (result.ok === false) { notify(res.message ?? "지울 수 없는 작업이 있습니다.", "error"); return; }
        const w = (result.warnings ?? []) as Json[];
        if (w.length) warn = "\n" + w.map((x) => String(x.message ?? x)).join("\n");
      }
      if (!(await confirm(`선택한 행과 하위 ${sub.length}행을 삭제합니다.${warn}`, { ok: "삭제", danger: true }))) return;
      const r = removeSubtree(rows, sel);
      commit(r.rows, dropDepsOf(deps, new Set(r.removed)), false);
      setSel("");
    } catch (e) { notify(e instanceof ApiError ? e.message : "삭제 점검에 실패했습니다.", "error"); }
    finally { setBusy(false); }
  }

  async function resetEdits() {
    if (!(await confirm("저장하지 않은 바꿈을 버리고 마지막 저장 상태로 되돌립니다.", { ok: "초기화", danger: true }))) return;
    setRows(orig.current.rows); setDeps(orig.current.deps); setErrs({ byRow: new Map(), general: [] }); setCell(null);
  }

  async function forecastToPlan() {
    setBusy(true);
    try {
      const i = idx(sel);
      const target = i > 0 ? rows.slice(i, subtreeEnd(rows, i)).filter((r) => !r.isNew).map((r) => ({ task_key: r.key })) : [];
      const res = await act("forecast_to_plan", {}, { rows: target });
      const list = (((res.result ?? {}) as Json).rows ?? []) as Json[];
      let nr = rows;
      for (const x of list) {
        const key = String(x.task_key);
        const r = nr.find((y) => y.key === key);
        if (!r) continue;
        const from = String(x.plan_from), to = String(x.plan_to);
        nr = patchRow(nr, key, { plan_from: from, plan_to: to, plan_days: parseDay(to) - parseDay(from) + 1 }, orig.current.map);
      }
      commit(nr, deps, false);
      notify(res.message ?? `${list.length}건을 예상 일정으로 바꿨습니다. [저장]해야 반영됩니다.`);
    } catch (e) { notify(e instanceof ApiError ? e.message : "예상일정 반영에 실패했습니다.", "error"); }
    finally { setBusy(false); }
  }

  async function toggleAuto() {
    if (dirty) { notify("저장하지 않은 바꿈이 있습니다. 먼저 저장하세요.", "error"); return; }
    try {
      const res = await act("set_auto_schedule", { on: !autoOn });
      notify(res.message ?? "자동일정을 바꿨습니다.");
      setHead((h) => (h ? { ...h, auto_schedule_yn: !autoOn } : h));
    } catch (e) { notify(e instanceof ApiError ? e.message : "바꾸지 못했습니다.", "error"); }
  }

  async function forceUnlock() {
    if (!(await confirm("다른 사람의 편집을 풀면 그 사람의 저장하지 않은 바꿈이 버려집니다. 계속하시겠습니까?", { ok: "잠금 해제", danger: true }))) return;
    try { const res = await act("lock_force", {}); notify(res.message ?? "잠금을 풀었습니다."); await load(cond); }
    catch (e) { notify(e instanceof ApiError ? e.message : "풀지 못했습니다.", "error"); }
  }

  async function save() {
    if (!editing) return;
    const input = buildSaveInput(rows, deps);
    setBusy(true); setErrs({ byRow: new Map(), general: [] }); setMsg("");
    try {
      const res = await act("save_wbs", { deps: input.deps }, { rows: input.rows });
      notify(res.message ?? "저장했습니다.");
      savedOnce.current = true;
      setSaveWarn((((res.result ?? {}) as Json).warnings as Json[] | undefined ?? []).map((w) => String(w.message ?? "")).filter(Boolean));
      await load(cond);
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        const m = mapSaveErrors(e.errors, input.keys);
        const cyc = e.body.cycle_ids as unknown;
        if (Array.isArray(cyc) && cyc.length) m.general.unshift(`선행작업이 순환합니다: ID ${cyc.join(" → ")}`);
        setErrs(m); setMsg(e.message);
      } else if (e instanceof ApiError) {
        setMsg(e.message); // 409 lock_lost·delete_blocked·project_closed, 403
        if (e.code === "lock_lost" || e.code === "lock_required") notify("편집 잠금이 없습니다. 편집을 다시 시작하세요.", "error");
      } else notify("저장하지 못했습니다.", "error");
    } finally { setBusy(false); }
  }

  async function jump(id: string, rowsBody?: Json[]) {
    try {
      const j = await post<JumpResponse>(`${apiPrefix}/jump/${id}`, { rows: rowsBody ?? [{ pjt_seq: pjt }] });
      shell.openScreen(j.key ? { programId: j.program_id, key: j.key } : j.init ? { programId: j.program_id, init: j.init } : { programId: j.program_id, cond: j.cond ?? {} });
    } catch (e) { notify(e instanceof ApiError ? e.message : "화면을 열지 못했습니다.", "error"); }
  }
  const jumpClean = (id: string) => { if (dirty) { notify("편집 중이면 먼저 저장하세요.", "error"); return; } void jump(id); };

  async function query() {
    if (dirty && !(await confirm("저장하지 않은 바꿈이 있습니다. 버리고 조회할까요?", { ok: "버리고 조회", danger: true }))) return;
    await load(cond);
  }

  // ---------------------------------------------------------------- 파생 값
  const idxs = useMemo(() => visibleIndexes(rows, collapsed, level), [rows, collapsed, level]);
  const rowKeys = useMemo(() => idxs.map((i) => rows[i]!.key), [idxs, rows]);
  const axis = useMemo(() => {
    const ds: unknown[] = [today];
    for (const r of rows) ds.push(r.v.plan_from, r.v.plan_to, r.v.fc_to, r.v.act_from);
    for (const d of (head?.due_markers ?? []) as Json[]) ds.push(d.due_date);
    return axisFor(ds, scale, today);
  }, [rows, head, scale, today]);
  const hdr = useMemo(() => headerRows(axis, scale), [axis, scale]);
  const bars = useMemo(() => ganttBars(rows, idxs, axis, showCrit), [rows, idxs, axis, showCrit]);
  const lines = useMemo(() => depLines(deps, idxs, rows, bars, ROW_H, showCrit), [deps, idxs, rows, bars, showCrit]);
  const dim = useMemo(() => new Set(rows.filter((r) => r.v.hit === false && r.depth > 0).map((r) => r.key)), [rows]);
  const gates: Marker[] = useMemo(() => ((head?.gate_markers ?? []) as Json[]).filter((g) => g.task_key).map((g, i) => ({
    key: `g${i}`, rowKey: String(g.task_key), date: String(g.plan_to ?? ""), label: String(g.gate_code ?? "GR"), title: [g.gate_code, g.gate_name, g.status_name].filter(Boolean).join(" "),
  })).filter((g) => g.date), [head]);
  const dues: DueMarker[] = useMemo(() => ((head?.due_markers ?? []) as Json[]).filter((d) => d.due_date).map((d) => ({
    date: String(d.due_date), label: `납기 ${String(d.due_date).slice(5)}${d.erp_unit_no ? ` ${d.erp_unit_no}` : ""}`,
  })), [head]);

  const shownCols = useMemo(() => columns.filter((c) => visCols.includes(c.name) || c.name === "task_name"), [columns, visCols]);
  const tableW = shownCols.reduce((a, c) => a + c.w, 0) + 34;
  const tlW = axisWidth(axis);

  const predDirty = useMemo(() => {
    const s = new Set<string>();
    for (const r of rows) if (predText(rows, deps, r.key) !== (r.isNew ? "" : predText(orig.current.rows, orig.current.deps, r.key))) s.add(r.key);
    return s;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, deps]);

  const toggleCollapse = (key: string) => setCollapsed((s) => { const n = new Set(s); if (n.has(key)) n.delete(key); else n.add(key); return n; });
  const allParents = useMemo(() => new Set(rows.filter((_, i) => hasChildren(rows, i)).map((r) => r.key)), [rows]);

  // 좌우 창의 세로 스크롤을 맞춘다.
  const leftRef = useRef<HTMLDivElement>(null);
  const rightRef = useRef<HTMLDivElement>(null);
  const sync = (from: "l" | "r") => {
    const a = from === "l" ? leftRef.current : rightRef.current, b = from === "l" ? rightRef.current : leftRef.current;
    if (a && b && a.scrollTop !== b.scrollTop) b.scrollTop = a.scrollTop;
  };
  // 처음 그릴 때 Today가 보이게 가운데로 옮긴다.
  const scrolled = useRef(false);
  useEffect(() => {
    if (head && !scrolled.current && rightRef.current) {
      scrolled.current = true;
      rightRef.current.scrollLeft = Math.max(0, (parseDay(today) - axis.start) * axis.px - 200);
    }
  }, [head, axis, today]);

  const startDrag = (e: React.MouseEvent) => {
    e.preventDefault();
    const x0 = e.clientX, w0 = leftW;
    const mv = (ev: MouseEvent) => setLeftW(Math.max(240, Math.min(window.innerWidth - 300, w0 + ev.clientX - x0)));
    const up = () => { window.removeEventListener("mousemove", mv); window.removeEventListener("mouseup", up); };
    window.addEventListener("mousemove", mv); window.addEventListener("mouseup", up);
  };

  // ---------------------------------------------------------------- 칸 그리기
  const optionsFor = (col: ColCfg, r: WRow): Opt[] => {
    const list = (k: string) => (codes[k] ?? []).filter((c) => (c.use_yn === false || c.use_yn === "N" ? false : true));
    switch (col.edit) {
      case "type": return list("2004").filter((c) => c.name !== "PROJECT").map((c) => ({ value: c.code, label: c.name }));
      case "flag": return list("2005").map((c) => ({ value: c.code, label: c.name }));
      case "proc": return list("2006").map((c) => ({ value: c.code, label: c.name }));
      case "unit": return ((options.units ?? []) as Json[]).map((u) => ({ value: String(u.unit_seq), label: String(u.unit_name ?? u.erp_unit_no ?? u.unit_seq) }));
      case "approver": return team.filter((m) => m.can_approve !== false).map((m) => ({ value: String(m.user_seq), label: m.user_name }));
      case "deliv": return ((options.deliv_kinds ?? []) as Json[]).map((k) => ({ value: String(k.kind_seq), label: String(k.kind_name) }));
      default: void r; return [];
    }
  };
  const currentValue = (col: ColCfg, r: WRow): string => {
    const v = r.v;
    switch (col.edit) {
      case "type": return String(v.task_type_cd ?? "");
      case "flag": return String(v.task_flag_cd ?? "");
      case "proc": return String(v.proc_cd ?? "");
      case "unit": return v.unit_seq == null ? "" : String(v.unit_seq);
      case "approver": return v.approver_user_seq == null ? "" : String(v.approver_user_seq);
      case "deliv": return v.deliv_kind_seq == null ? "" : String(v.deliv_kind_seq);
      case "text": return String(v.task_name ?? "");
      case "int": return v.plan_days == null ? "" : String(v.plan_days);
      case "date": return v[col.name] == null ? "" : String(v[col.name]).slice(0, 10);
      case "pred": return predText(rows, deps, r.key);
      default: return "";
    }
  };

  const renderCell = (c: ColCfg, r: WRow, i: number): ReactNode => {
    const text = cellText(c.name, r, i, rows, deps);
    const can = isEditable(c, r, i, rows, { editing, canApprover: !!role.can_edit_approver });
    const isEdit = cell?.key === r.key && cell.col === c.name;
    const stageName = c.name === "task_name" && r.v.task_type === "STAGE";

    if (c.name === "task_name") {
      const caret = hasChildren(rows, i)
        ? <button className="mr-1 w-3 shrink-0 text-ink-2" aria-label={collapsed.has(r.key) ? "펴기" : "접기"} aria-expanded={!collapsed.has(r.key)} onClick={(e) => { e.stopPropagation(); toggleCollapse(r.key); }}>{collapsed.has(r.key) ? "▸" : "▾"}</button>
        : <span className="mr-1 inline-block w-3 shrink-0" />;
      const ml = r.depth * 14;
      if (isEdit && can) {
        return (
          <div className="flex items-center" style={{ paddingLeft: ml }}>{caret}
            {stageName
              ? <SelectEditor value={String(r.v.stage_seq ?? "")} opts={((options.stages ?? []) as Json[]).map((s) => ({ value: String(s.stage_seq), label: String(s.stage_name) }))}
                  onCommit={(v) => { applyStage(r.key, v); setCell(null); }} onCancel={() => setCell(null)} />
              : <TextEditor value={currentValue(c, r)} kind="text" onCommit={(v) => { applyCell(r.key, c, v); setCell(null); }} onCancel={() => setCell(null)} />}
          </div>
        );
      }
      return <div className="flex items-center" style={{ paddingLeft: ml, fontWeight: hasChildren(rows, i) || r.depth <= 1 ? 600 : 400 }}>{caret}<span className="truncate">{text || (can ? "작업을 입력하세요." : "")}</span>{!!r.v.module_text && <span className="ml-1 shrink-0 text-ink-2">{String(r.v.module_text)}</span>}</div>;
    }
    if (c.edit === "check") {
      return <input type="checkbox" checked={!!r.v.is_milestone} disabled={!can} aria-label="마일스톤" onClick={(e) => e.stopPropagation()} onChange={(e) => applyCell(r.key, c, e.target.checked)} />;
    }
    if (isEdit && can) {
      if (c.edit === "assign") return <span className="text-ink-2">배정 창에서 고칩니다.</span>;
      if (["type", "flag", "proc", "unit", "approver", "deliv"].includes(c.edit ?? "")) {
        return <SelectEditor value={currentValue(c, r)} opts={optionsFor(c, r)} blank={c.edit !== "type"} onCommit={(v) => { applyCell(r.key, c, v); setCell(null); }} onCancel={() => setCell(null)} />;
      }
      return <TextEditor value={currentValue(c, r)} kind={c.edit === "int" ? "int" : c.edit === "date" ? "date" : "text"} onCommit={(v) => { applyCell(r.key, c, v); setCell(null); }} onCancel={() => setCell(null)} />;
    }
    if (c.name === "status_cd" && text) {
      const tone = text.includes("지연") ? "#c0392b" : text.includes("완료") ? "#2c6fbb" : text.includes("시작") ? "#9aa0a6" : "#1f8a8a";
      return <span className="flex items-center gap-1"><span className="inline-block h-2 w-2 shrink-0 rounded-full" style={{ background: tone }} />{text}</span>;
    }
    if (c.name === "done_rate" && text) return <span title={`${Number(r.v.done_rate).toFixed(1)}%`}>{text}</span>;
    return <span className="truncate">{text}</span>;
  };

  const isDirtyCell = (c: ColCfg, r: WRow) => {
    if (c.name === "pred_text") return predDirty.has(r.key);
    if (c.name === "task_name" && r.isNew) return true;
    return r.dirty.includes(dirtyFieldOf(c.name)) || (c.name === "plan_days" && r.dirty.includes("plan_days"));
  };

  const rowErr = (key: string) => errs.byRow.get(key);
  const cellErr = (key: string, col: string) => rowErr(key)?.filter((e) => errColumn(e.field) === col).map((e) => e.message).join(" ");

  const openCell = (c: ColCfg, r: WRow, i: number) => {
    if (!isEditable(c, r, i, rows, { editing, canApprover: !!role.can_edit_approver })) return;
    if (c.edit === "assign") { setAssignKey(r.key); return; }
    if (c.edit === "check") return;
    setCell({ key: r.key, col: c.name });
  };

  const empty = !!head?.empty_wbs;
  const banner = String(head?.banner ?? "");
  const openCounts = (head?.open_counts ?? null) as Json | null;
  const warnings = (head?.warnings ?? []) as Json[];
  const catchup = head?.catchup as Json | null | undefined;
  const showTable = view !== "gantt", showGantt = view !== "table";

  const toolBtn = (label: string, onClick: () => void, o?: { disabled?: boolean; primary?: boolean; pressed?: boolean; title?: string }) => (
    <button className={`btn ${o?.primary ? "btn-primary" : ""}`} disabled={busy || o?.disabled} aria-pressed={o?.pressed} title={o?.title} onClick={onClick}>{label}</button>
  );

  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 p-2"
      onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); void save(); } }}>
      {/* 툴바 */}
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="작업 툴바">
        {toolBtn("조회", () => void query(), { primary: true })}
        <span className="btn-sep" />
        {editing
          ? toolBtn("종료", () => void endEdit())
          : toolBtn("편집", () => void startEdit(), { disabled: !canEdit || !head, title: closed ? String(head?.edit_blocked_reason ?? "") : lock.state === "other" ? "다른 사람이 편집 중입니다." : undefined })}
        {toolBtn("저장", () => void save(), { disabled: !editing })}
        {toolBtn("추가", addRow, { disabled: !editing })}
        {toolBtn("삭제", () => void deleteRow(), { disabled: !editing })}
        {toolBtn("내리기", () => structural(indent), { disabled: !editing, title: `하위로 (깊이 ${MAX_DEPTH}단까지)` })}
        {toolBtn("올리기", () => structural(outdent), { disabled: !editing })}
        {toolBtn("아래로", () => move(1), { disabled: !editing })}
        {toolBtn("위로", () => move(-1), { disabled: !editing })}
        {toolBtn("초기화", () => void resetEdits(), { disabled: !editing || !dirty })}
        {toolBtn("예상일정 반영", () => void forecastToPlan(), { disabled: !editing || !role.is_pm, title: "선택 행(없으면 전체)의 계획을 예상 일정으로" })}
        {role.can_set_auto_schedule ? toolBtn("자동일정", () => void toggleAuto(), { pressed: autoOn, primary: autoOn, title: "켜면 날짜·선행을 고칠 때 후속 작업을 민다" }) : null}
        {role.can_force_unlock && lock.state === "other" ? toolBtn("잠금 해제", () => void forceUnlock()) : null}
        <span className="btn-sep" />
        {role.can_baseline ? toolBtn("초기계획", () => jumpClean("to_baseline_init")) : null}
        {role.can_baseline ? toolBtn("변경계획", () => jumpClean("to_baseline_change")) : null}
        {toolBtn("계획비교", () => void jump("to_compare"), { disabled: !head })}
        {role.can_template ? toolBtn("템플릿에서 만들기", () => jumpClean("to_template")) : null}
        {auth.can_excel ? toolBtn("엑셀다운", () => void excel.run(), { disabled: !head }) : null}
        <span className="flex-1" />
        {busy && <span className="text-ink-2">처리 중...</span>}
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="보기 설정">
        <span className="text-ink-2">눈금</span>
        {SCALES.map((s) => <button key={s} className={`btn ${s === scale ? "btn-primary" : ""}`} aria-pressed={s === scale} onClick={() => setScale(s)}>{s}</button>)}
        <span className="btn-sep" />
        <label className="flex items-center gap-1"><span className="text-ink-2">레벨별</span>
          <select className="inp" style={{ width: 80 }} aria-label="레벨별" value={level ?? ""} onChange={(e) => { setLevel(e.target.value ? Number(e.target.value) : null); setCollapsed(new Set()); }}>
            <option value="">전체</option>{Array.from({ length: MAX_DEPTH }, (_, n) => n + 1).map((n) => <option key={n} value={n}>{n}단계</option>)}
          </select></label>
        <button className="btn" onClick={() => { setLevel(null); setCollapsed(new Set()); }}>전체펼치기</button>
        <button className="btn" onClick={() => setCollapsed(new Set(allParents))}>모두 접기</button>
        <button className="btn" onClick={() => setFieldDlg(true)}>필드보기</button>
        <button className={`btn ${showCrit ? "btn-primary" : ""}`} aria-pressed={showCrit} onClick={() => setShowCrit((v) => !v)}>크리티컬 패스</button>
        <span className="btn-sep" />
        {(["both", "table", "gantt"] as View[]).map((v) => <button key={v} className={`btn ${view === v ? "btn-primary" : ""}`} aria-pressed={view === v} onClick={() => setView(v)}>{v === "both" ? "함께 보기" : v === "table" ? "Table View" : "Gantt View"}</button>)}
      </div>

      <CondBar fields={condFields} cond={cond} programId={def.program_id} readonlyNames={Object.keys(fixed)}
        onChange={(p) => setCond((c) => ({ ...c, ...p }))} onQuery={() => void query()} />

      {/* 표 위 글: 잠금 상태, Catch-Up 연결, 열린 건수 */}
      {head && (
        <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-0.5" aria-label="편집 상태">
          <span className={lock.state === "other" ? "text-danger" : editing ? "font-semibold text-accent" : "text-ink-2"}>{banner}</span>
          {head.pjt_name ? <span className="text-ink-2">{String(head.pjt_no ?? "")} {String(head.pjt_name)}</span> : null}
          {head.mgmt_status ? <span className="text-ink-2">{String(head.mgmt_status)}</span> : null}
          {openCounts && (Number(openCounts.pending_req_cnt) > 0 || Number(openCounts.open_overrun_cnt) > 0 || Number(openCounts.active_catchup_cnt) > 0) && (
            <span className="text-ink-2">승인 요청 {String(openCounts.pending_req_cnt ?? 0)} · Over-run {String(openCounts.open_overrun_cnt ?? 0)} · Catch-Up {String(openCounts.active_catchup_cnt ?? 0)}</span>
          )}
        </div>
      )}
      {catchup?.text ? <div className="shrink-0 border border-line bg-warn-soft px-2 py-1">{String(catchup.text)}</div> : null}
      {(msg || errs.general.length > 0) && (
        <div className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger" role="alert">
          {msg && <div>{msg}</div>}
          {errs.general.map((m, n) => <div key={n}>{m}</div>)}
          {[...errs.byRow.entries()].map(([k, es]) => {
            const r = rows[idx(k)];
            return <div key={k}>ID {idx(k) + 1}{r?.v.task_name ? ` ${String(r.v.task_name)}` : ""}: {es.map((e) => e.message).join(" ")}</div>;
          })}
        </div>
      )}
      {(saveWarn.length > 0 || warnings.length > 0) && (
        <details className="shrink-0 border border-line bg-warn-soft px-2 py-1" open={saveWarn.length > 0}>
          <summary className="cursor-pointer">점검 결과 {saveWarn.length + warnings.length}건</summary>
          {saveWarn.map((w, n) => <div key={`s${n}`}>{w}</div>)}
          {warnings.map((w, n) => <div key={`w${n}`}>{String(w.message ?? "")}{w.count ? ` (${String(w.count)}건)` : ""}</div>)}
        </details>
      )}

      {/* 표 + 간트 */}
      <div className="flex min-h-[240px] flex-1 border border-line bg-panel" role="region" aria-label="작업 표와 간트">
        {showTable && (
          <div ref={leftRef} className="relative shrink-0 overflow-x-auto overflow-y-hidden" style={{ width: showGantt ? leftW : "100%", flex: showGantt ? undefined : 1 }}
            onScroll={() => sync("l")} onWheel={(e) => { if (rightRef.current && !e.shiftKey && showGantt) rightRef.current.scrollTop += e.deltaY; else if (leftRef.current && !showGantt) leftRef.current.scrollTop += e.deltaY; }}>
            <div style={{ width: tableW, minWidth: "100%" }}>
              <div className="sticky top-0 z-[5] flex border-b border-line bg-head font-semibold" style={{ height: HEAD_H * 2 }}>
                {shownCols.map((c) => <div key={c.name} className="flex shrink-0 items-end truncate border-r border-line-soft px-1.5 pb-0.5" style={{ width: c.w, justifyContent: c.num ? "flex-end" : "flex-start" }}>{c.label}</div>)}
                <div className="shrink-0" style={{ width: 34 }} />
              </div>
              {idxs.map((i) => {
                const r = rows[i]!;
                const on = sel === r.key;
                const errs1 = rowErr(r.key);
                return (
                  <div key={r.key} className={`flex border-b border-line-soft ${on ? "bg-accent-soft" : "hover:bg-[#f7f8f9]"}`}
                    style={{ height: ROW_H, opacity: dim.has(r.key) ? 0.4 : 1, outline: errs1 ? "1px solid var(--color-danger)" : undefined, outlineOffset: -1 }}
                    title={errs1?.map((e) => e.message).join("\n")} onClick={() => setSel(r.key)} aria-selected={on}>
                    {shownCols.map((c) => {
                      const can = isEditable(c, r, i, rows, { editing, canApprover: !!role.can_edit_approver });
                      const ce = cellErr(r.key, c.name);
                      return (
                        <div key={c.name} className="flex shrink-0 items-center overflow-hidden border-r border-line-soft px-1.5"
                          style={{ width: c.w, justifyContent: c.num ? "flex-end" : "flex-start", background: ce ? "var(--color-danger-soft)" : isDirtyCell(c, r) ? YELLOW : editing && c.edit && !can && i > 0 ? "var(--color-ro)" : undefined, color: editing && !r.v.in_scope && i > 0 ? "var(--color-ink-2)" : undefined, cursor: can ? "text" : "default" }}
                          title={ce || undefined} onClick={() => openCell(c, r, i)}>
                          {renderCell(c, r, i)}
                        </div>
                      );
                    })}
                    <div className="flex shrink-0 items-center justify-center" style={{ width: 34 }}>
                      {!r.isNew && i > 0 && <button className="text-ink-2 hover:text-accent" aria-label={`${r.v.task_name ?? ""} 작업 상세`} title="작업 상세" onClick={(e) => { e.stopPropagation(); void jump("open_detail", [{ task_seq: r.v.task_seq, pjt_seq: pjt }]); }}>🔍</button>}
                    </div>
                  </div>
                );
              })}
              <div style={{ height: 24 }} />
              {empty && !editing && (
                <div className="p-6 text-center" style={{ position: "sticky", left: 0, width: "100%" }}>
                  <div className="mb-2 text-ink-2">아직 작업이 없습니다.</div>
                  <div className="flex justify-center gap-2">
                    {role.can_template ? <button className="btn btn-primary" onClick={() => jumpClean("to_template")}>템플릿에서 만들기</button> : null}
                    {canEdit ? <button className="btn" onClick={() => void startEdit()}>빈 WBS로 시작</button> : null}
                  </div>
                </div>
              )}
              {!head && !msg && <div className="p-4 text-ink-2">프로젝트를 고르고 조회하세요.</div>}
            </div>
          </div>
        )}
        {showTable && showGantt && <div className="w-[5px] shrink-0 cursor-col-resize bg-line-soft hover:bg-accent" role="separator" aria-label="표와 간트 사이 조절" onMouseDown={startDrag} />}
        {showGantt && (
          <div ref={rightRef} className="min-w-0 flex-1 overflow-auto" onScroll={() => sync("r")}>
            <WbsChart axis={axis} top={hdr.top} bottom={hdr.bottom} width={tlW} bars={bars} lines={lines} rowKeys={rowKeys} dim={dim} selected={sel}
              today={head ? today : null} gates={gates} dues={dues} onSelect={setSel} />
            <div style={{ height: 24 }} />
          </div>
        )}
      </div>

      {fieldDlg && (
        <Modal title="필드보기" onClose={() => setFieldDlg(false)} width={360}
          footer={<><button className="btn" onClick={() => { setVisCols(DEFAULT_VISIBLE); localStorage.removeItem(COL_KEY); }}>기본값</button><button className="btn btn-primary" onClick={() => setFieldDlg(false)}>닫기</button></>}>
          <div className="grid grid-cols-2 gap-x-3 gap-y-1">
            {columns.map((c) => (
              <label key={c.name} className="flex items-center gap-1.5">
                <input type="checkbox" checked={visCols.includes(c.name) || c.name === "task_name"} disabled={c.name === "task_name"}
                  onChange={(e) => { const n = e.target.checked ? [...visCols, c.name] : visCols.filter((x) => x !== c.name); setVisCols(n); try { localStorage.setItem(COL_KEY, JSON.stringify(n)); } catch { /* 저장 공간 없음 */ } }} />
                {c.label}
              </label>
            ))}
          </div>
        </Modal>
      )}
      {assignKey && (() => {
        const r = rows[idx(assignKey)];
        if (!r) return null;
        return (
          <AssigneeDialog team={team} current={(r.v.assignees as Assignee[] | undefined) ?? []} onClose={() => setAssignKey("")}
            onSave={(list) => { commit(patchRow(rows, r.key, { assignees: asJsonList(list), assignee_text: mainAssigneeName(list) }, orig.current.map), deps, false); setAssignKey(""); }} />
        );
      })()}
      {excel.dialog}
    </div>
  );
}
