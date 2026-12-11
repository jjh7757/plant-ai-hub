// 화면 정의(JSON)를 받아 버튼 줄 → 조회조건 → 머리 → 탭 → 시트를 그린다.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, download, get, post, qs, saveBase64File } from "../api/client";
import type {
  ActionDef, ActionResponse, CodeHelpResponse, ShowValue, DefResponse, Field, Json, JumpDef, JumpResponse, QueryResponse, SaveResponse, ScreenAuth, ScreenDef, SheetDef,
} from "../api/types";
import { useAuth } from "../auth/AuthProvider";
import { NO_BADGE, badgeCount, badgeStaleAfterEdit, pressBadge, type BadgeState } from "../logic/badges";
import { parseReasonRequired, type ReasonRequired } from "../logic/excel";
import { groupRanges, mergeQuerySheets, stripPasswords, tabOfHeadField, tabOfSheet, visibleForTab, type SheetState } from "../logic/fields";
import { actionRows, buildActionBody, patchHeadData, patchSheets, sendsUnsaved } from "../logic/action";
import { resultFile } from "../logic/files";
import { jumpToOpenRequest, withFixed } from "../logic/nav";
import { headState, isDirtyRows, deleteRows, newRow, patchRow, type Row } from "../logic/rows";
import {
  buildSaveRequest, emptyErrors, helpContext, helpFill, keyOf, mapErrors, resolveDefaults, uniqueMessages, type MappedErrors,
} from "../logic/save";
import { AttachTab, ApprovalStatusPopup, ChangeLogPopup } from "../parts/Parts";
import { useDialogs } from "../shell/Dialogs";
import { getRegisteredScreen, useShell } from "../shell/ShellContext";
import { CodeHelpDialog, searchCodeHelp } from "./CodeHelpDialog";
import { FieldEditor } from "./FieldEditor";
import { ExcelReasonDialog } from "./ExcelReasonDialog";
import { ParamsDialog } from "./ParamsDialog";
import { Sheet } from "./Sheet";
import { ShowOnceDialog } from "./ShowOnceDialog";

export interface ScreenViewProps {
  docId: string;
  programId: string;
  apiPrefix: string;
  /** Jump로 열린 새 문서를 채울 값 */
  init?: JumpResponse["init"];
  /** 액션의 `open`으로 열린 문서의 키 */
  openKey?: Json;
  /** Jump ③: 조회조건을 채워 바로 조회한다 */
  openCond?: Json;
  /** 메뉴 노드의 고정 조건: 모든 조회 요청에 덮어 넣고 그 칸은 읽기 전용 */
  fixedCond?: Json;
}

export function ScreenView(props: ScreenViewProps) {
  const [loaded, setLoaded] = useState<DefResponse | null>(null);
  const [err, setErr] = useState("");
  const shell = useShell();

  useEffect(() => {
    let live = true;
    get<DefResponse>(`${props.apiPrefix}/def`)
      .then((r) => { if (live) { setLoaded(r); shell.setTitle(props.docId, r.def.name); } })
      .catch((e) => live && setErr(e instanceof ApiError ? e.message : "화면 정의를 받지 못했습니다."));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.apiPrefix, props.docId]);

  if (err) return <div className="p-6 text-danger" role="alert">{err}</div>;
  if (!loaded) return <div className="p-6 text-ink-2">화면을 불러오는 중...</div>;
  if (!loaded.auth.can_read) return <div className="p-6 text-danger">이 화면을 볼 권한이 없습니다.</div>;
  if (loaded.def.kind === "custom") {
    const C = getRegisteredScreen(loaded.def.component);
    return C
      ? <C def={loaded.def} auth={loaded.auth} apiPrefix={props.apiPrefix} docId={props.docId} openCond={props.openCond} openKey={props.openKey} fixedCond={props.fixedCond} />
      : <div className="p-6 text-danger">등록되지 않은 화면 컴포넌트입니다: {String(loaded.def.component)}</div>;
  }
  return <ScreenBody {...props} def={loaded.def} auth={loaded.auth} />;
}


// ---------------------------------------------------------------------------

interface HeadState { data: Json; orig: Json | null; isNew: boolean; touched: boolean }

interface HelpRequest {
  field: Field; q: string; initial?: CodeHelpResponse; ctx: Json;
  apply: (patch: Json) => void;
}

interface ParamsFail { errors: Record<string, string>; message: string }

const ATTACH = "__attach";
const ROW_ATTACH = "__row_attach";
const EMPTY: ReadonlySet<string> = new Set();

const BTN_LABEL: Record<string, string> = {
  new: "신규", query: "조회", save: "저장", delete_row: "행삭제", delete: "삭제",
};

const sameKey = (keys: string[], row: Json, key: Json) => keys.length > 0 && keys.every((k) => String(row[k]) === String(key[k]));

function ScreenBody({ docId, apiPrefix, init, openKey, openCond, fixedCond, def, auth }: ScreenViewProps & { def: ScreenDef; auth: ScreenAuth }) {
  const { user } = useAuth();
  const { notify, confirm } = useDialogs();
  const shell = useShell();
  const sheetDefs = useMemo(() => def.sheets ?? [], [def.sheets]);
  const sheetIds = useMemo(() => sheetDefs.map((s) => s.id), [sheetDefs]);
  const leftIds = useMemo(() => def.layout?.left ?? [], [def.layout]);
  /** select_query 시트(왼쪽 칸이 아니어도 된다: 위 시트 → 아래 시트) */
  const selectIds = useMemo(() => (def.sheets ?? []).filter((s) => s.select_query).map((s) => s.id), [def.sheets]);
  const keepIds = useMemo(() => [...new Set([...leftIds, ...selectIds])], [leftIds, selectIds]);
  const hasSelect = selectIds.length > 0;
  const condAll = useMemo(() => [...(def.cond ?? []), ...(def.cond_more ?? [])], [def.cond, def.cond_more]);
  const canWrite = auth.can_rw;

  const [cond, setCond] = useState<Json>(() => withFixed({ ...resolveDefaults(condAll, user), ...(openCond ?? {}) }, fixedCond));
  const makeHead = useCallback((withInit: boolean): HeadState => {
    const data = def.head ? { ...resolveDefaults(def.head.fields, user, new Date(), { cond }), ...(withInit ? init?.head ?? {} : {}) } : {};
    return { data, orig: null, isNew: !!def.head, touched: withInit && !!init?.head };
  }, [def.head, init, user, cond]);
  const makeRows = useCallback((withInit: boolean, only?: string[]): Record<string, Row[]> => {
    const out: Record<string, Row[]> = {};
    for (const s of sheetDefs) if (!only || only.includes(s.id)) out[s.id] = withInit ? (init?.sheets?.[s.id] ?? []).map((r) => newRow(r)) : [];
    return out;
  }, [sheetDefs, init]);

  const [head, setHead] = useState<HeadState>(() => makeHead(true));
  const [ss, setSs] = useState<SheetState>(() => ({ rows: makeRows(true), totals: {}, columns: {} }));
  const sheets = ss.rows;
  const setSheets = useCallback((u: (r: Record<string, Row[]>) => Record<string, Row[]>) => setSs((s) => ({ ...s, rows: u(s.rows) })), []);
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});
  const [errors, setErrors] = useState<MappedErrors>(emptyErrors());
  const [topMsg, setTopMsg] = useState("");
  const [errorSeq, setErrorSeq] = useState(0);
  const [busy, setBusy] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [activeSheet, setActiveSheet] = useState(sheetDefs[0]?.id ?? "");
  const [activeTab, setActiveTab] = useState(def.tabs?.[0]?.id ?? (def.attach ? ATTACH : def.row_attach ? ROW_ATTACH : ""));
  /** 행 첨부: 방금 올려 새로 생긴 묶음({문서 키: 묶음}). 시트 행을 고치지 않는다(저장 대상이 아니라서) */
  const [rowGroups, setRowGroups] = useState<Record<string, number>>({});
  const [help, setHelp] = useState<HelpRequest | null>(null);
  const [paramsFor, setParamsFor] = useState<{ action: ActionDef; rows?: Json[] } | null>(null);
  const [popup, setPopup] = useState<"change_log" | "appr_status" | null>(null);
  const [queried, setQueried] = useState(false);
  /** 한 번만 보여 주는 값(액션 응답의 show). 창을 닫으면 지운다. */
  const [showOnce, setShowOnce] = useState<ShowValue[] | null>(null);
  /** 왼쪽 목록에서 고른 행의 키(select_query) */
  const [leftSel, setLeftSel] = useState<{ sid: string; key: Json } | null>(null);
  /** 건수 배지(정의에 badges가 있을 때만 쓴다): 조회 응답의 건수와 눌려 있는 배지 */
  const [badgeCounts, setBadgeCounts] = useState<Record<string, number> | undefined>(undefined);
  const [badgeState, setBadgeState] = useState<BadgeState>(NO_BADGE);
  /** 엑셀 내려받기 사유 확인 창(409 reason_required) */
  const [excelReason, setExcelReason] = useState<ReasonRequired | null>(null);

  // ---- 파생 값 ----
  const key = def.head ? keyOf(def.head.key, head.data) : null;
  const headDirty = def.head ? (head.isNew ? head.touched : headState(head.data, head.orig, false) !== "") : false;
  const rightDirty = headDirty || sheetDefs.some((s) => !keepIds.includes(s.id) && isDirtyRows(sheets[s.id] ?? []));
  const dirty = headDirty || sheetDefs.some((s) => isDirtyRows(sheets[s.id] ?? []));
  useEffect(() => { shell.setDirty(docId, dirty); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [dirty, docId]);
  const sheetDefOf = (sid: string): SheetDef | undefined => {
    const sd = sheetDefs.find((s) => s.id === sid);
    return sd && ss.columns[sid] ? { ...sd, columns: ss.columns[sid]! } : sd;
  };

  // ---- 오류 처리 ----
  const refsRef = useRef<Record<string, string[]>>({});
  function handleError(e: unknown, refs?: Record<string, string[]>) {
    if (!(e instanceof ApiError)) { notify("알 수 없는 오류가 났습니다.", "error"); return; }
    if (e.status === 401) return; // 로그인 화면으로 이미 보냈다
    if (e.status === 422) {
      const m = mapErrors(e.errors, refs ?? refsRef.current);
      setErrors(m); setTopMsg(e.message); setErrorSeq((n) => n + 1);
      // 탭 안에 놓인 항목·시트에 오류가 오면 그 탭으로 옮겨 간다.
      const tid = Object.keys(m.head).map((n) => tabOfHeadField(tabs, n)).find(Boolean)
        ?? Object.keys(m.sheets).filter((sid) => Object.values(m.sheets[sid] ?? {}).some((r) => Object.keys(r).length)).map((sid) => tabOfSheet(tabs, sid)).find(Boolean);
      if (tid) setActiveTab(tid);
      return;
    }
    notify(e.message, "error"); // 403 권한 없음, 409 지금 상태에서 할 수 없음, 그 밖
  }
  const clearErrors = () => { setErrors(emptyErrors()); setTopMsg(""); };
  // 칸을 가리키지 못한 오류 문장 중 위쪽 message와 같은 것은 한 번만 보인다.
  const shownMsgs = uniqueMessages(topMsg, ...errors.general);

  // ---- 문서 채우기 ----
  function applyQuery(res: QueryResponse, reset: boolean) {
    if (def.head) setHead(res.head ? { data: stripPasswords(def.head.fields, res.head), orig: stripPasswords(def.head.fields, res.head), isNew: false, touched: false } : makeHead(false));
    setSs((s) => mergeQuerySheets(s, sheetIds, res.sheets, reset));
    setSelected((sel) => (reset ? {} : sel));
    if (res.badges) setBadgeCounts(res.badges);
  }

  async function doQuery(opts?: { key?: Json; from?: string; condOverride?: Json }) {
    setBusy(true); clearErrors();
    try {
      const body: Json = { cond: withFixed(opts?.condOverride ?? cond, fixedCond) };
      if (opts?.key) body.key = opts.key;
      if (opts?.from) body.from = opts.from;
      const res = await post<QueryResponse>(`${apiPrefix}/query`, body);
      applyQuery(res, !opts?.from);
      setQueried(true);
      if (!opts?.from && !opts?.key) setLeftSel(null);
      if (def.head && !hasSelect && !res.head) notify("조회된 문서가 없습니다.");
      else if (!def.head && !Object.values(res.sheets ?? {}).some((x) => x.rows.length)) notify("조회된 내용이 없습니다.");
    } catch (e) { handleError(e); } finally { setBusy(false); }
  }

  // Jump·액션의 open으로 열린 문서의 첫 조회
  const openedRef = useRef(false);
  useEffect(() => {
    if (openCond !== undefined && !openedRef.current) { openedRef.current = true; void doQuery({ condOverride: cond }); return; }
    if (openKey && !openedRef.current) { openedRef.current = true; void doQuery({ key: openKey, condOverride: def.head ? cond : { ...cond, ...openKey } }); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const confirmDiscard = async () => !dirty || await confirm("저장하지 않은 변경이 있습니다. 버리고 계속할까요?", { ok: "버리고 계속" });

  // ---- 왼쪽 목록에서 행 고르기 (규격 2.5절) ----
  async function pickRow(sd: SheetDef, row: Row) {
    if (row.state === "A" || !sd.key) return;
    const k = keyOf(sd.key, row.data);
    if (!k || (leftSel?.sid === sd.id && sameKey(sd.key, k, leftSel.key))) return;
    if (rightDirty && !(await confirm("오른쪽에 저장하지 않은 변경이 있습니다. 버리고 다른 행을 고를까요?", { ok: "버리고 이동" }))) return;
    setLeftSel({ sid: sd.id, key: k });
    await doQuery({ key: k, from: sd.id });
  }

  // ---- 버튼 ----
  async function onNew() {
    if (!(await confirmDiscard())) return;
    clearErrors();
    setHead(makeHead(false));
    if (keepIds.length) { setSheets((r) => ({ ...r, ...makeRows(false, sheetIds.filter((i) => !keepIds.includes(i))) })); setLeftSel(null); }
    else { setSs({ rows: makeRows(false), totals: {}, columns: {} }); }
    setSelected({});
  }
  async function onQuery() {
    if (!(await confirmDiscard())) return;
    await doQuery();
  }
  async function onSave() {
    if (!canWrite) return;
    const hs = def.head ? (head.isNew ? "A" : headState(head.data, head.orig, false)) : "";
    const built = buildSaveRequest(def, { data: head.data, state: hs }, sheets);
    // 왼쪽 목록 화면에서 고른 행이 없고 머리를 건드리지 않았으면 머리는 보내지 않는다.
    if (hasSelect && !leftSel && !head.touched) built.request.head = null;
    if (!built.hasChanges) { notify("저장할 변경 내용이 없습니다."); return; }
    refsRef.current = built.refs;
    setBusy(true); clearErrors();
    try {
      const res = await post<SaveResponse>(`${apiPrefix}/save`, built.request);
      notify(res.message ?? "저장했습니다.");
      if (res.show?.length) setShowOnce(res.show);
      if (hasSelect) {
        // 저장 뒤에는 {cond}로 왼쪽을 다시 채우고, 고르고 있던 행이 있으면 다시 골라 오른쪽을 채운다.
        const res1 = await post<QueryResponse>(`${apiPrefix}/query`, { cond: withFixed(cond, fixedCond) });
        applyQuery(res1, true);
        const sd = leftSel ? sheetDefs.find((s) => s.id === leftSel.sid) : undefined;
        const still = sd && leftSel && (res1.sheets?.[sd.id]?.rows ?? []).some((r) => sameKey(sd.key ?? [], r, leftSel.key));
        if (sd && leftSel && still) {
          const res2 = await post<QueryResponse>(`${apiPrefix}/query`, { cond: withFixed(cond, fixedCond), key: leftSel.key, from: sd.id });
          applyQuery(res2, false);
        } else setLeftSel(null);
      } else {
        // 서버가 정한 키(번호 채번 등)로 다시 조회해 화면을 서버 값으로 맞춘다.
        const k = def.head && res.key && Object.keys(res.key).length ? res.key : undefined;
        const res2 = await post<QueryResponse>(`${apiPrefix}/query`, { cond: withFixed(cond, fixedCond), ...(k ? { key: k } : {}) });
        applyQuery(res2, true);
      }
      setQueried(true);
    } catch (e) { handleError(e, built.refs); } finally { setBusy(false); }
  }
  async function onDeleteRow() {
    const sid = activeSheet;
    const sel = selected[sid];
    if (!sel?.size) { notify("삭제할 행을 먼저 고르세요."); return; }
    setSheets((s) => ({ ...s, [sid]: deleteRows(s[sid] ?? [], sel) }));
    setSelected((s) => ({ ...s, [sid]: new Set() }));
  }
  async function onDelete() {
    if (!key) { notify("삭제할 문서를 먼저 조회하세요.", "error"); return; }
    if (!(await confirm("이 문서를 삭제할까요? 삭제하면 되돌릴 수 없습니다.", { ok: "삭제", danger: true }))) return;
    setBusy(true);
    try {
      const res = await post<{ message?: string }>(`${apiPrefix}/delete`, { key });
      notify(res.message ?? "삭제했습니다.");
      clearErrors(); setHead(makeHead(false)); setSs({ rows: makeRows(false), totals: {}, columns: {} }); setSelected({});
    } catch (e) { handleError(e); } finally { setBusy(false); }
  }
  async function onExcel(reason?: string) {
    const c = withFixed(reason ? { ...cond, _reason: reason } : cond, fixedCond);
    try { await download(`${apiPrefix}/excel${qs(c)}`, `${def.name}.xlsx`); }
    catch (e) {
      // 대외비 이상 행이 있어 사유가 필요하면 사유를 받아 다시 부른다. 그 밖의 409·403은 메시지만 보인다.
      const need = e instanceof ApiError ? parseReasonRequired(e.code, e.status, e.body) : null;
      if (need && !reason) { setExcelReason(need); return; }
      handleError(e);
    }
  }

  // ---- 건수 배지: 누르면 그 cond를 지금 조회조건에 덮어 다시 조회하고, 같은 배지를 다시 누르면 푼다 ----
  async function onBadge(id: string) {
    if (!(await confirmDiscard())) return;
    const r = pressBadge(cond, def.badges ?? [], id, badgeState);
    setCond(r.cond); setBadgeState(r.state);
    await doQuery({ condOverride: r.cond });
  }

  const selectedRows = (sid: string): Row[] => (sheets[sid] ?? []).filter((r) => selected[sid]?.has(r.rid));

  /** 액션을 부른다. 입력 창이 열려 있을 때 422가 `params` 칸을 가리키면 창에 남긴다(반환값). 그 밖은 null(창을 닫는다). */
  async function runAction(a: ActionDef, rows: Json[] | undefined, params: Json | undefined): Promise<ParamsFail | null> {
    setBusy(true); clearErrors();
    const hs = def.head ? (head.isNew ? "A" : headState(head.data, head.orig, false)) : "";
    // send: 지금 조회조건·머리 전체·시트의 바뀐 행을 같이 싣는다(규격 2.6절)
    const built = buildActionBody(a, def, { key, rows, params, cond: withFixed(cond, fixedCond), head: { data: head.data, state: hs }, sheets });
    try {
      const res = await post<ActionResponse>(`${apiPrefix}/actions/${a.id}`, built.body);
      if (res.message) notify(res.message);
      if (res.show?.length) setShowOnce(res.show);
      if (res.patch) {
        // 머리 값과 키가 같은 시트 행의 값을 바꾼다(고친 행 U). 다시 조회하지 않는다. 저장은 사용자가 한다.
        const p = res.patch;
        if (p.head && def.head) setHead((h) => ({ ...h, data: patchHeadData(h.data, p.head), touched: true }));
        if (p.sheets) setSheets((cur) => patchSheets(sheetDefs, cur, p.sheets));
      }
      const file = resultFile(res.result); // result.data_b64 + result.file_name이 있으면 파일로 저장
      if (file) saveBase64File(file.name, file.b64, file.type);
      if (res.rows) {
        // 시트에 새 행(A)으로 붙이고 다시 조회하지 않는다. 저장은 사용자가 [저장]을 눌러야 된다.
        const add = res.rows;
        setSheets((cur) => {
          const next = { ...cur };
          for (const [sid, list] of Object.entries(add)) next[sid] = [...(next[sid] ?? []), ...list.map((r) => newRow(r))];
          return next;
        });
      }
      if (res.rows || res.patch) return null;
      if (res.open_url) window.open(res.open_url, "_blank", "noopener,noreferrer");
      if (res.open) shell.openScreen({ programId: res.open.program_id, key: res.open.key });
      // 다른 화면을 여는 open이 아니면 원래 문서의 상태가 바뀌었을 수 있어 다시 조회한다(open_url만 있어도).
      if (!res.open) { if (key) await doQuery({ key }); else if (queried) await doQuery(); }
      return null;
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && a.params?.length) {
        const m = mapErrors(e.errors, {});
        return { errors: m.params, message: e.message };
      }
      handleError(e, a.send?.includes("sheets") ? built.refs : undefined);
      return null;
    } finally { setBusy(false); }
  }

  async function onAction(a: ActionDef) {
    if (a.scope === "doc") {
      // 머리·시트의 값을 보내는 버튼은 저장하지 않은 값을 쓰려는 것이라 막지 않는다
      if (dirty && !sendsUnsaved(a)) { notify("저장하지 않은 변경이 있습니다. 먼저 저장하세요.", "error"); return; }
      if (!key) { notify("먼저 문서를 조회하세요.", "error"); return; }
    }
    const rows = a.scope === "rows" ? actionRows(a, selectedRows(activeSheet)) : undefined;
    if (a.scope === "rows" && !rows?.length) { notify("처리할 행을 먼저 고르세요.", "error"); return; }
    if (a.ask && !(await confirm(a.ask))) return;
    if (a.params?.length) { setParamsFor({ action: a, rows }); return; }
    await runAction(a, rows, undefined);
  }

  async function onJump(j: JumpDef, only?: Json) {
    let rows: Json[];
    if (only) rows = [only];
    else if (j.from === "head") rows = [head.data];
    else {
      rows = selectedRows(j.from).map((r) => r.data);
      if (!rows.length) { notify("Jump할 행을 먼저 고르세요.", "error"); return; }
    }
    setBusy(true);
    try {
      const res = await post<JumpResponse>(`${apiPrefix}/jump/${j.id}`, { rows });
      shell.openScreen(jumpToOpenRequest(res));
    } catch (e) { handleError(e); } finally { setBusy(false); }
  }

  // ---- 공통 부품: 변경내역·결재 ----
  /** 부품이 쓰는 키: 머리가 있으면 머리의 항목 값, 없으면 마지막으로 만진 시트에서 고른 행의 값 */
  function partKey(name: string): unknown {
    if (def.head) return head.data[name];
    return selectedRows(activeSheet)[0]?.data[name];
  }
  const clKey = def.change_log ? partKey(def.change_log.key) : undefined;
  const apprKey = def.appr ? partKey(def.appr.key) : undefined;
  const hasVal = (v: unknown) => v !== undefined && v !== null && v !== "";

  async function onApprSubmit() {
    if (!def.appr || !hasVal(apprKey)) return;
    if (dirty) { notify("저장하지 않은 변경이 있습니다. 먼저 저장하세요.", "error"); return; }
    setBusy(true);
    try {
      const res = await post<{ message?: string; open_url?: string }>(`sy/appr/${encodeURIComponent(def.appr.doc_kind_cd)}/${encodeURIComponent(String(apprKey))}/submit`);
      if (res.message) notify(res.message);
      if (res.open_url) window.open(res.open_url, "_blank", "noopener,noreferrer");
      if (key) await doQuery({ key }); else await doQuery();
    } catch (e) { handleError(e); } finally { setBusy(false); }
  }

  // ---- 코드도움 ----
  function helpCtx(f: Field, row: Json | null): Json {
    return helpContext(f, row, head.data, cond);
  }
  async function openHelp(f: Field, q: string, row: Json | null, apply: (patch: Json) => void) {
    if (!f.help) return;
    const ctx = helpCtx(f, row);
    if (q === "") { setHelp({ field: f, q, ctx, apply }); return; }
    try {
      const res = await searchCodeHelp(f.help, q, def.program_id, ctx);
      // 한 건이면 창을 띄우지 않고 바로 채운다.
      if (res.rows.length === 1) apply(helpFill(f, res.rows[0]));
      else setHelp({ field: f, q, initial: res, ctx, apply });
    } catch (e) { handleError(e); }
  }
  const clearPatch = (f: Field): Json => {
    const base = f.name.replace(/_seq$/, "");
    const names = [f.name, `${base}_cd`, `${base}_no`, `${base}_nm`, ...Object.values(f.help_map ?? {})];
    return Object.fromEntries(names.map((n) => [n, null]));
  };

  // ---- 값 바꾸기 ----
  const patchHead = (patch: Json) => {
    setHead((h) => ({ ...h, data: { ...h.data, ...patch }, touched: true }));
    setErrors((e) => { const n = { ...e.head }; for (const k of Object.keys(patch)) delete n[k]; return { ...e, head: n }; });
  };
  const patchCond = (patch: Json) => {
    setCond((c) => ({ ...c, ...patch }));
    if (badgeStaleAfterEdit(badgeState, patch)) setBadgeState(NO_BADGE); // 배지가 덮은 칸을 직접 고치면 배지 강조를 푼다
    setErrors((e) => { const n = { ...e.cond }; for (const k of Object.keys(patch)) delete n[k]; return { ...e, cond: n }; });
  };
  const patchSheetRow = (sid: string, rid: string, patch: Json) => {
    setSheets((s) => ({ ...s, [sid]: (s[sid] ?? []).map((r) => (r.rid === rid ? patchRow(r, patch) : r)) }));
    setErrors((e) => {
      const rowErr = e.sheets[sid]?.[rid];
      if (!rowErr) return e;
      const n = { ...rowErr }; for (const k of Object.keys(patch)) delete n[k];
      return { ...e, sheets: { ...e.sheets, [sid]: { ...e.sheets[sid], [rid]: n } } };
    });
  };
  const addRow = (sid: string) => {
    const sd = sheetDefs.find((s) => s.id === sid);
    if (!sd) return;
    setSheets((s) => ({ ...s, [sid]: [...(s[sid] ?? []), newRow(resolveDefaults(sheetDefOf(sid)?.columns ?? sd.columns, user, new Date(), { cond, head: head.data }))] }));
    setActiveSheet(sid);
  };

  // ---- 그리기 ----
  const has = (b: string) => def.buttons.includes(b);

  const renderField = (f: Field, data: Json, readOnly: boolean, onChange: (p: Json) => void, error: string | undefined, variant: "box" | "cell", onEnterQuery?: () => void) => (
    <FieldEditor field={f} data={data} readOnly={readOnly} variant={variant} error={error}
      masked={!!f.amount && data[f.name] === null && !auth.can_amount}
      onChange={onChange} onEnterQuery={onEnterQuery}
      onHelp={(q) => void openHelp(f, q, data, onChange)}
      onClear={() => onChange(clearPatch(f))} />
  );

  const renderCond = (list: Field[]) => groupRanges(visibleForTab(list, activeTab)).map((g) =>
    g.kind === "single" ? (
      <CondItem key={g.field.name} f={g.field}>
        {renderField(g.field, cond, !!fixedCond && g.field.name in fixedCond, patchCond, errors.cond[g.field.name], "box", () => void onQuery())}
      </CondItem>
    ) : (
      <label key={g.from.name} className="flex items-center gap-1.5">
        <span className="lbl">{g.from.label}</span>
        <span style={{ width: 128 }}>{renderField(g.from, cond, !!fixedCond && g.from.name in fixedCond, patchCond, errors.cond[g.from.name], "box", () => void onQuery())}</span>
        <span className="text-ink-2">~</span>
        <span style={{ width: 128 }}>{renderField(g.to, cond, !!fixedCond && g.to.name in fixedCond, patchCond, errors.cond[g.to.name], "box", () => void onQuery())}</span>
      </label>
    ));

  const sheetEl = (sid: string): ReactNode => {
    const sd = sheetDefOf(sid);
    if (!sd) return null;
    const curRid = sd.select_query && leftSel?.sid === sid ? (sheets[sid] ?? []).find((r) => sameKey(sd.key ?? [], r.data, leftSel.key))?.rid : undefined;
    return (
      <div key={sid} className="flex min-h-[180px] flex-1 basis-0 flex-col">
        <Sheet
          def={sd} rows={sheets[sid] ?? []} total={ss.totals[sid]} canWrite={canWrite} canAmount={auth.can_amount}
          errors={errors.sheets[sid]} selected={selected[sid] ?? EMPTY}
          onSelectedChange={(n) => setSelected((s) => ({ ...s, [sid]: n }))}
          onPatch={(rid, patch) => patchSheetRow(sid, rid, patch)}
          onAddRow={sd.row_add === false ? undefined : () => addRow(sid)}
          onHelp={(row, f, q) => void openHelp(f, q, row.data, (patch) => patchSheetRow(sid, row.rid, patch))}
          onClearHelp={(row, f) => patchSheetRow(sid, row.rid, clearPatch(f))}
          onRowPick={sd.select_query ? (row) => void pickRow(sd, row) : undefined} currentRid={curRid}
          onRowDoubleClick={sd.dblclick_jump ? (row) => { const j = def.jumps?.find((x) => x.id === sd.dblclick_jump); if (j) void onJump(j, row.data); } : undefined}
          onFocusSheet={() => setActiveSheet(sid)} errorFocusSeq={errorSeq}
        />
      </div>
    );
  };

  const tabs = def.tabs ?? [];
  const leftWidth = def.layout?.left_width ?? 320;
  const placedHead = new Set(tabs.flatMap((t) => t.head_fields ?? []));
  const headFields = def.head?.fields.filter((f) => !f.hidden && !placedHead.has(f.name)) ?? [];
  const unplaced = sheetDefs.filter((s) => !leftIds.includes(s.id) && !tabs.some((t) => t.blocks.includes(s.id) || t.left?.includes(s.id)));

  /** 머리 항목 격자. 위쪽 머리 영역과, 탭의 head_fields가 같이 쓴다. 값은 어디에 놓여도 머리의 값이다. */
  const headGrid = (fields: Field[]) => (
    <div className="grid grid-cols-12 gap-x-3 gap-y-1">
      {fields.map((f) => {
        const span = f.width && f.width <= 12 ? f.width : f.type === "textarea" ? 12 : 3;
        const ro = !!f.readonly || !canWrite || (!!f.key_edit && !head.isNew);
        return (
          <label key={f.name} className="grid grid-cols-[88px_1fr] items-center gap-1.5" style={{ gridColumn: `span ${span} / span ${span}` }}>
            <span className={`lbl ${f.required ? "req" : ""}`} title={f.label}>{f.label}</span>
            {renderField(f, head.data, ro, patchHead, errors.head[f.name], "box")}
          </label>
        );
      })}
    </div>
  );

  const headPanel = def.head && headFields.length > 0 && <div className="panel shrink-0 p-2">{headGrid(headFields)}</div>;

  const tabsPanel = (
    <>
      {(tabs.length > 0 || def.attach || def.row_attach) && (
        <div className="tab-strip shrink-0">
          {tabs.map((t) => <button key={t.id} className={`tab ${activeTab === t.id ? "on" : ""}`} onClick={() => { setActiveTab(t.id); const f = t.blocks[0] ?? t.left?.[0]; if (f) setActiveSheet(f); }}>{t.label}</button>)}
          {def.attach && <button className={`tab ${activeTab === ATTACH ? "on" : ""}`} onClick={() => setActiveTab(ATTACH)}>첨부파일관리</button>}
          {def.row_attach && <button className={`tab ${activeTab === ROW_ATTACH ? "on" : ""}`} onClick={() => { setActiveTab(ROW_ATTACH); setActiveSheet(def.row_attach!.sheet); }}>{def.row_attach.label ?? "행 첨부"}</button>}
        </div>
      )}
      <div className="flex min-h-[200px] flex-1 flex-col gap-2">
        {tabs.map((t) => (
          <div key={t.id} className={activeTab === t.id ? "flex min-h-0 flex-1 gap-2" : "hidden"}>
            {!!t.left?.length && <div className="flex shrink-0 flex-col gap-2" style={{ width: leftWidth }}>{t.left.map(sheetEl)}</div>}
            <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
              {!!t.head_fields?.length && def.head && (
                <div className="panel shrink-0 p-2">{headGrid(def.head.fields.filter((f) => !f.hidden && t.head_fields!.includes(f.name)))}</div>
              )}
              {t.blocks.map(sheetEl)}
            </div>
          </div>
        ))}
        {unplaced.map((s) => sheetEl(s.id))}
        {def.attach && (
          <div className={activeTab === ATTACH ? "min-h-0 flex-1" : "hidden"}>
            <AttachTab programId={def.program_id} groupSeq={head.data.attach_group_seq} canWrite={canWrite}
              onNewGroup={(g) => patchHead({ attach_group_seq: g })} />
          </div>
        )}
        {def.row_attach && (() => {
          const ra = def.row_attach;
          const row = selectedRows(ra.sheet)[0];
          const rk = row?.data[ra.key];
          const hasKey = rk !== undefined && rk !== null && rk !== "";
          return (
            <div className={activeTab === ROW_ATTACH ? "min-h-0 flex-1" : "hidden"}>
              {hasKey ? (
                <AttachTab key={String(rk)} programId={def.program_id} rowKey={rk} canWrite={canWrite}
                  groupSeq={rowGroups[String(rk)] ?? row.data.attach_group_seq}
                  onNewGroup={(g) => setRowGroups((m) => ({ ...m, [String(rk)]: g }))} />
              ) : (
                <div className="p-4 text-center text-ink-2">{row ? "이 행에는 첨부할 문서가 없습니다." : `위 시트에서 행을 고르면(왼쪽 선택 칸) 그 행의 ${ra.label ?? "첨부"}를 올리고 볼 수 있습니다.`}</div>
              )}
            </div>
          );
        })()}
      </div>
    </>
  );

  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 overflow-auto p-2"
      onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); if (has("save") && canWrite) void onSave(); } }}>
      {/* 버튼 줄 */}
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="버튼 줄">
        {has("new") && canWrite && <button className="btn" disabled={busy} onClick={() => void onNew()}>{BTN_LABEL.new}</button>}
        {has("query") && <button className="btn btn-primary" disabled={busy} onClick={() => void onQuery()}>{BTN_LABEL.query}</button>}
        {has("save") && canWrite && <button className="btn" disabled={busy} onClick={() => void onSave()}>{BTN_LABEL.save}</button>}
        {has("delete_row") && canWrite && <button className="btn" disabled={busy} onClick={() => void onDeleteRow()}>{BTN_LABEL.delete_row}</button>}
        {has("delete") && canWrite && <button className="btn btn-danger" disabled={busy || !key} onClick={() => void onDelete()}>{BTN_LABEL.delete}</button>}
        {def.change_log && <button className="btn" disabled={!hasVal(clKey)} onClick={() => setPopup("change_log")}>변경내역</button>}
        {def.appr && canWrite && <button className="btn" disabled={busy || !hasVal(apprKey)} onClick={() => void onApprSubmit()}>결재상신</button>}
        {def.appr && <button className="btn" disabled={!hasVal(apprKey)} onClick={() => setPopup("appr_status")}>결재상태</button>}
        {has("query") && auth.can_excel && <button className="btn" disabled={busy} onClick={() => void onExcel()}>엑셀</button>}
        {!!def.jumps?.length && <span className="btn-sep" />}
        {def.jumps?.map((j) => <button key={j.id} className="btn" disabled={busy} onClick={() => void onJump(j)}>{j.label}</button>)}
        {!!def.actions?.length && <span className="btn-sep" />}
        {def.actions?.filter((a) => a.need !== "rw" || canWrite).map((a) => (
          <button key={a.id} className="btn" disabled={busy} onClick={() => void onAction(a)}>{a.label}</button>
        ))}
        <span className="flex-1" />
        {busy && <span className="text-ink-2">처리 중...</span>}
      </div>

      {shownMsgs.length > 0 && (
        <div className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger" role="alert">
          {shownMsgs.map((m) => <div key={m}>{m}</div>)}
        </div>
      )}

      {/* 조회조건 */}
      {condAll.length > 0 && (
        <div className="panel shrink-0 p-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            {renderCond(def.cond ?? [])}
            {!!def.cond_more?.length && (
              <button className="btn" onClick={() => setMoreOpen((v) => !v)} aria-expanded={moreOpen}>추가조회조건 {moreOpen ? "▴" : "▾"}</button>
            )}
          </div>
          {moreOpen && (
            <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line-soft pt-1.5">{renderCond(def.cond_more ?? [])}</div>
          )}
        </div>
      )}

      {/* 건수 배지: 정의에 badges가 있을 때만 */}
      {!!def.badges?.length && (
        <div className="flex shrink-0 flex-wrap items-center gap-1" role="group" aria-label="건수 배지">
          {def.badges.map((b) => {
            const n = badgeCount(badgeCounts, b.id);
            const on = badgeState.activeId === b.id;
            return (
              <button key={b.id} type="button" aria-pressed={on} disabled={busy}
                className={`btn ${on ? "btn-primary" : ""}`} onClick={() => void onBadge(b.id)}>
                {b.label}{n !== null ? ` ${n.toLocaleString()}` : ""}
              </button>
            );
          })}
        </div>
      )}

      {leftIds.length > 0 ? (
        <div className="flex min-h-[320px] flex-1 gap-2">
          <div className="flex shrink-0 flex-col gap-2" style={{ width: leftWidth }}>{leftIds.map(sheetEl)}</div>
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">{headPanel}{tabsPanel}</div>
        </div>
      ) : <>{headPanel}{tabsPanel}</>}

      {help && (
        <CodeHelpDialog title={`${help.field.label} 코드도움`} kind={help.field.help ?? ""} programId={def.program_id} ctx={help.ctx}
          initialQ={help.q} initial={help.initial}
          onPick={(r) => { help.apply(helpFill(help.field, r)); setHelp(null); }} onClose={() => setHelp(null)} />
      )}
      {paramsFor && (
        <ParamsDialog title={paramsFor.action.label} fields={paramsFor.action.params ?? []}
          run={(v) => runAction(paramsFor.action, paramsFor.rows, v)} onClose={() => setParamsFor(null)} />
      )}
      {showOnce && <ShowOnceDialog values={showOnce} onClose={() => setShowOnce(null)} />}
      {excelReason && <ExcelReasonDialog info={excelReason} onSubmit={(r) => onExcel(r)} onClose={() => setExcelReason(null)} />}
      {popup === "change_log" && def.change_log && (
        <ChangeLogPopup programId={def.program_id} tables={def.change_log.tables} keyValue={clKey} onClose={() => setPopup(null)} />
      )}
      {popup === "appr_status" && def.appr && (
        <ApprovalStatusPopup docKind={def.appr.doc_kind_cd} keyValue={apprKey} onClose={() => setPopup(null)} />
      )}
    </div>
  );
}

function CondItem({ f, children }: { f: Field; children: ReactNode }) {
  const w = f.width && f.width > 12 ? f.width : f.type === "help" ? 230 : f.type === "check" ? undefined : 150;
  return (
    <label className="flex items-center gap-1.5">
      <span className="lbl">{f.label}</span>
      <span style={{ width: w }}>{children}</span>
    </label>
  );
}
