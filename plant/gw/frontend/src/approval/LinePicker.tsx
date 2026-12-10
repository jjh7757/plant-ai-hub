// 02-07 결재선 지정 창(02 5.7절). 03-03이 `결재선 지정` 버튼으로 연다. 창은 아무것도 저장하지 않고 [확인]이 결재선을 돌려준다.
// 판정(막음·경고·안내, 추천과 다름)은 서버 `line/validate`가 한다. 화면은 담기·빼기마다 다시 물어 그 결과를 보이기만 한다.
// 수정 범위(고정·더하기만·자유)는 서버 검증이 최종이고, 화면은 같은 규칙으로 단추를 잠가 실수를 줄인다.
import { get, Modal, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { buildOrgTree, visibleRows, type OrgNode } from "../lib/orgTree";
import { errMsg, qs } from "../lib/format";
import { Badge } from "../parts/Badge";
import { TabStrip } from "../parts/TabStrip";
import { send } from "./http";
import type { LineRecv, LineSet, LineStep, LineView, SuggestResp } from "./types";
import { toLinesPayload } from "./types";

export interface PickerCtx {
  formSeq: number; formName: string; amount: number | null; secGrade: string; secGradeName: string; pjtNo: string; pjtPmEmpNo: string;
  drafterLabel: string; drafterDept: string;
}
interface EmpRow { emp_no: string; name: string; label: string; grade?: string; duty?: string; dept_name?: string; badges?: string[] }
interface Check { emp_no: string; ok: boolean; reason: string | null; label: string; dept_name?: string | null; absence: { from_date: string; to_date: string; delegate_label?: string | null } | null }
interface VItem { level: "막음" | "경고" | "안내"; code: string; message: string }
interface Validation { ok: boolean; items: VItem[]; diff_text?: string; final_auth_order?: number | null; reg_rev?: number }
interface Fav { fav_seq: number; fav_name: string; form_name: string; items: number; last_used_at?: string | null; stale_yn?: boolean; stale_note?: string | null }
interface FavPreview {
  fav_seq: number; fav_name: string; approvals: { order: number; line_kind: "결재" | "협조"; emp_no: string; label: string; notes?: string[] }[];
  receivers: LineRecv[]; viewers: LineView[];
  removed: { line_kind: string; emp_no?: string | null; dept_cd?: string | null; saved_label?: string; reason: string }[]; notes?: string[];
}
type Sel = { kind: "emp"; row: EmpRow } | { kind: "dept"; node: OrgNode } | null;

/** 추천(`line/suggest`)을 창이 다루는 결재선으로 옮긴다. */
export function suggestToLines(s: SuggestResp): LineSet {
  return {
    steps: s.steps.map((st) => ({ emp_no: st.emp_no, line_kind: st.line_kind as "결재" | "협조", label: st.label, dept_name: st.dept_name, fixed: !!st.fixed_yn })),
    receivers: s.receivers.map((r) => ({ kind: r.kind as "사원" | "부서", emp_no: r.emp_no, dept_cd: r.dept_cd, label: r.label })),
    viewers: s.viewers.map((v) => ({ emp_no: v.emp_no, label: v.label })),
  };
}

export const suggestBody = (c: Pick<PickerCtx, "formSeq" | "amount" | "secGrade" | "pjtNo" | "pjtPmEmpNo">) => ({
  form_seq: c.formSeq, amount: c.amount ?? undefined, sec_grade: c.secGrade || undefined, pjt_no: c.pjtNo || undefined, pjt_pm_emp_no: c.pjtPmEmpNo || undefined,
});

export function LinePicker({ ctx, initial, onConfirm, onClose }: { ctx: PickerCtx; initial: LineSet | null; onConfirm: (l: LineSet) => void; onClose: () => void }) {
  const { notify, confirm } = useDialogs();
  const [suggest, setSuggest] = useState<SuggestResp | null>(null);
  const [lines, setLines] = useState<LineSet>(initial ?? { steps: [], receivers: [], viewers: [] });
  const [valid, setValid] = useState<Validation | null>(null);
  const [vErr, setVErr] = useState("");
  const [tab, setTab] = useState<"조직도" | "결재선 불러오기">("조직도");
  const [info, setInfo] = useState<Record<string, Check>>({});
  const [announce, setAnnounce] = useState("");
  const [favDlg, setFavDlg] = useState(false);
  const base = useMemo(() => suggestBody(ctx), [ctx]);

  // 추천: 창을 열 때 한 번. 넘겨 받은 결재선이 없으면 추천으로 채운다.
  useEffect(() => {
    let live = true;
    send<SuggestResp>("POST", "al/line/suggest", base).then((s) => { if (!live) return; setSuggest(s); if (!initial) setLines(suggestToLines(s)); })
      .catch((e) => live && setVErr(errMsg(e)));
    return () => { live = false; };
  }, [base, initial]);

  const scope = suggest?.edit_scope ?? "자유";
  const recommended = useMemo(() => new Set((suggest?.steps ?? []).map((s) => s.emp_no)), [suggest]);
  const fixedSet = useMemo(() => new Set((suggest?.steps ?? []).filter((s) => s.fixed_yn).map((s) => s.emp_no)), [suggest]);
  const locked = (s: LineStep) => scope === "고정" || fixedSet.has(s.emp_no) || (scope === "더하기만" && recommended.has(s.emp_no));

  // 검증: 담기·빼기마다 다시(짧게 모아서).
  const seq = useRef(0);
  useEffect(() => {
    if (!suggest) return;
    const mine = ++seq.current;
    const t = setTimeout(() => {
      send<Validation>("POST", "al/line/validate", { ...base, lines: toLinesPayload(lines) })
        .then((v) => { if (mine === seq.current) { setValid(v); setVErr(""); } })
        .catch((e) => { if (mine === seq.current) { setValid(null); setVErr(errMsg(e)); } });
    }, 200);
    return () => clearTimeout(t);
  }, [lines, suggest, base]);

  // 칸마다 지금 상태(부재·자격)를 묻는다.
  const askCheck = useCallback(async (emp_nos: string[]) => {
    const need = emp_nos.filter((n) => !(n in info));
    if (!need.length) return;
    try {
      const r = await send<{ rows: Check[] }>("POST", "al/line/emp-check", { emp_nos: need.slice(0, 200), sec_grade: ctx.secGrade || undefined });
      setInfo((o) => ({ ...o, ...Object.fromEntries(r.rows.map((c) => [c.emp_no, c])) }));
    } catch { /* 표시만 빠진다 */ }
  }, [info, ctx.secGrade]);
  useEffect(() => { void askCheck([...lines.steps.map((s) => s.emp_no), ...lines.viewers.map((v) => v.emp_no)]); }, [lines, askCheck]);

  // ------------------------------------------------------------ 담기·빼기
  const say = (m: string) => { setAnnounce(m); };
  const inSteps = (emp: string) => lines.steps.some((s) => s.emp_no === emp);

  function addStep(row: EmpRow) {
    if (scope === "고정") return say("이 양식은 결재선을 바꿀 수 없습니다(고정).");
    if (inSteps(row.emp_no)) return say("이미 결재/협조에 있는 사람입니다.");
    if (row.emp_no === "") return;
    setLines((l) => ({ ...l, steps: [...l.steps, { emp_no: row.emp_no, line_kind: "결재", label: row.label, dept_name: row.dept_name }] }));
    say(`결재 ${lines.steps.length + 1}번째에 ${row.label}을(를) 담았습니다.`);
  }
  function addRecv(sel: NonNullable<Sel>) {
    if (sel.kind === "emp") {
      if (inSteps(sel.row.emp_no)) return say("이미 결재선에 있어 문서를 볼 수 있습니다.");
      if (lines.receivers.some((r) => r.emp_no === sel.row.emp_no)) return say("이미 수신에 있습니다.");
      setLines((l) => ({ ...l, receivers: [...l.receivers, { kind: "사원", emp_no: sel.row.emp_no, label: `${sel.row.label} / ${sel.row.dept_name ?? ""}` }] }));
      say(`수신에 ${sel.row.label}을(를) 담았습니다.`);
    } else {
      if (lines.receivers.some((r) => r.dept_cd === sel.node.dept_cd)) return say("이미 수신에 있습니다.");
      setLines((l) => ({ ...l, receivers: [...l.receivers, { kind: "부서", dept_cd: sel.node.dept_cd, label: `${sel.node.dept_name} (${sel.node.member_count ?? 0}명)` }] }));
      say(`수신에 ${sel.node.dept_name} 부서를 담았습니다.`);
    }
  }
  function addView(sel: NonNullable<Sel>) {
    if (sel.kind === "dept") return say("열람에는 부서를 담을 수 없습니다. 사람을 고르세요.");
    if (inSteps(sel.row.emp_no)) return say("이미 결재선에 있어 문서를 볼 수 있습니다.");
    if (lines.viewers.some((v) => v.emp_no === sel.row.emp_no)) return say("이미 열람에 있습니다.");
    setLines((l) => ({ ...l, viewers: [...l.viewers, { emp_no: sel.row.emp_no, label: `${sel.row.label} / ${sel.row.dept_name ?? ""}` }] }));
    say(`열람에 ${sel.row.label}을(를) 담았습니다.`);
  }
  const moveStep = (i: number, d: -1 | 1) => setLines((l) => {
    const j = i + d;
    if (j < 0 || j >= l.steps.length) return l;
    const steps = [...l.steps]; [steps[i], steps[j]] = [steps[j], steps[i]];
    return { ...l, steps };
  });
  const flip = (i: number) => setLines((l) => ({ ...l, steps: l.steps.map((s, k) => (k === i ? { ...s, line_kind: s.line_kind === "결재" ? "협조" : "결재" } : s)) }));
  const removeStep = (i: number) => setLines((l) => ({ ...l, steps: l.steps.filter((_, k) => k !== i) }));

  async function reset() {
    if (!(await confirm("결재선을 추천으로 되돌립니다."))) return;
    try {
      const s = await send<SuggestResp>("POST", "al/line/suggest", base);
      setSuggest(s); setLines(suggestToLines(s)); say("추천 결재선으로 되돌렸습니다.");
    } catch (e) { notify(errMsg(e), "error"); }
  }

  // 불러오기 결과를 수정 범위에 맞춰 합친다(02 7.7절 "수정 범위").
  function applyFav(p: FavPreview) {
    const favSteps: LineStep[] = p.approvals.map((a) => ({ emp_no: a.emp_no, line_kind: a.line_kind, label: a.label }));
    setLines((l) => {
      let steps = l.steps;
      if (scope === "더하기만") steps = [...l.steps, ...favSteps.filter((f) => !l.steps.some((s) => s.emp_no === f.emp_no))];
      else if (scope === "자유") steps = [...l.steps.filter((s) => fixedSet.has(s.emp_no)), ...favSteps.filter((f) => !fixedSet.has(f.emp_no))];
      return { steps, receivers: p.receivers, viewers: p.viewers };
    });
    say(`즐겨찾는 결재선 '${p.fav_name}'을(를) 불러왔습니다.`);
  }

  const blocks = valid?.items.filter((i) => i.level === "막음") ?? [];
  const canOk = !!valid && valid.ok && blocks.length === 0 && !vErr;
  const diff = valid?.diff_text;

  const tagsOf = (s: LineStep, i: number): string[] => {
    const t: string[] = [];
    if (fixedSet.has(s.emp_no)) t.push("고정");
    if (valid?.final_auth_order === i + 1 && s.line_kind === "결재") t.push("전결");
    if (suggest && !recommended.has(s.emp_no)) t.push("추가");
    if (ctx.pjtPmEmpNo && s.emp_no === ctx.pjtPmEmpNo) t.push("PM");
    const ab = info[s.emp_no]?.absence;
    if (ab) t.push(ab.delegate_label ? `부재 → ${ab.delegate_label.split(/[ (]/)[0]}` : "부재");
    return t;
  };

  return (
    <Modal title="결재선 지정" onClose={onClose} width={1040}
      footer={<div className="flex w-full flex-wrap items-center justify-end gap-1.5">
        <button className="btn mr-auto" onClick={() => setFavDlg(true)} disabled={lines.steps.length + lines.receivers.length + lines.viewers.length === 0}>+ 즐겨찾는 결재선에 추가</button>
        <button className="btn" onClick={() => void reset()}>초기화</button>
        <button className="btn" onClick={onClose}>취소</button>
        <button className="btn btn-primary" disabled={!canOk} onClick={() => { onConfirm({ ...lines, steps: lines.steps.map((s, i) => ({ ...s, tags: tagsOf(s, i) })) }); onClose(); }}>확인</button>
      </div>}>
      {/* 창 머리 */}
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 border border-line-soft bg-ground px-2 py-1">
        <span className="whitespace-nowrap rounded-sm border border-line bg-panel px-1.5 text-[12px] text-ink-2">{ctx.formName}</span>
        <span>기안자 {ctx.drafterLabel} / {ctx.drafterDept}</span>
        {ctx.amount !== null && <span>결재 금액 {ctx.amount.toLocaleString("ko-KR")}원</span>}
        <Badge tone={ctx.secGradeName === "대외비" ? "warn" : ctx.secGradeName === "통제기술" ? "danger" : "neutral"}>{ctx.secGradeName}</Badge>
        {suggest && <Badge tone="info" title="양식의 수정 범위">{scope}</Badge>}
        {suggest && <span className="text-[11px] text-ink-2">규칙 {suggest.rule_cd}{suggest.reg_rev ? ` · 전결 규정 ${suggest.reg_rev}판` : ""}{suggest.band_label ? ` · ${suggest.band_label}` : ""}</span>}
      </div>

      <div className="flex flex-col gap-2 md:flex-row" style={{ minHeight: 340 }}>
        {/* 왼쪽: 조직도 / 결재선 불러오기 */}
        <div className="flex min-w-0 flex-col md:w-[36%]">
          <TabStrip tabs={[{ id: "조직도" as const, label: "조직도" }, { id: "결재선 불러오기" as const, label: "결재선 불러오기" }]} value={tab} onChange={setTab} />
          <div className="min-h-0 flex-1 border border-t-0 border-line bg-panel p-1">
            {tab === "조직도"
              ? <OrgTab check={info} askCheck={askCheck} onAddStep={addStep} onAddRecv={addRecv} onAddView={addView} scopeLocked={scope === "고정"} />
              : <FavTab formSeq={ctx.formSeq} secGrade={ctx.secGrade} base={base} onApply={applyFav} />}
          </div>
        </div>
        {/* 가운데 단추는 조직도 탭 안에 둔다(고른 사람이 거기 있다). 오른쪽 상자 */}
        <div className="min-w-0 flex-1 space-y-2">
          <div>
            <div className="mb-1 font-semibold">결재/협조</div>
            <ol className="border border-line bg-panel">
              <li className="flex items-center gap-2 border-b border-line-soft bg-ro px-2 py-1 text-ink-2"><span className="w-5">기안</span><span className="min-w-0 truncate">{ctx.drafterLabel} / {ctx.drafterDept}</span><Badge>고정</Badge></li>
              {lines.steps.length === 0 && <li className="px-2 py-3 text-ink-2">조직도에서 사원을 골라 [결재/협조에 담기]를 누르세요</li>}
              {lines.steps.map((s, i) => {
                const lk = locked(s);
                return (
                  <li key={s.emp_no} className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line-soft px-2 py-1 last:border-b-0">
                    <span className="w-5 text-ink-2">{i + 1}</span>
                    <button type="button" className="btn" disabled={lk || scope === "고정"} onClick={() => flip(i)} aria-label={`${s.label} 구분 바꾸기`} title="결재 ↔ 협조">{s.line_kind}</button>
                    <span className="min-w-0 flex-1 truncate font-semibold" title={s.label}>{s.label}</span>
                    <span className="hidden text-[12px] text-ink-2 md:inline">{info[s.emp_no]?.dept_name ?? s.dept_name}</span>
                    {tagsOf(s, i).map((t) => <Badge key={t} tone={t === "고정" ? "neutral" : t === "전결" ? "info" : t.startsWith("부재") ? "warn" : "neutral"}>{t}</Badge>)}
                    <span className="ml-auto flex gap-1">
                      <button type="button" className="btn" disabled={lk || i === 0 || (scope !== "자유" && lk)} onClick={() => moveStep(i, -1)} aria-label={`${s.label} 위로`}>▲</button>
                      <button type="button" className="btn" disabled={lk || i === lines.steps.length - 1} onClick={() => moveStep(i, 1)} aria-label={`${s.label} 아래로`}>▼</button>
                      <button type="button" className="btn" disabled={lk} onClick={() => removeStep(i)} aria-label={`${s.label} 빼기`}>✕</button>
                    </span>
                  </li>
                );
              })}
            </ol>
          </div>
          <div className="grid gap-2 md:grid-cols-2">
            <div>
              <div className="mb-1 font-semibold">수신</div>
              <ul className="min-h-[34px] border border-line bg-panel">
                {lines.receivers.length === 0 && <li className="px-2 py-1 text-ink-2">없음</li>}
                {lines.receivers.map((r, i) => (
                  <li key={`${r.emp_no ?? r.dept_cd}`} className="flex items-center gap-2 border-b border-line-soft px-2 py-1 last:border-b-0">
                    <span className="min-w-0 flex-1 truncate" title={r.label}>{r.label}</span>
                    <button type="button" className="btn" onClick={() => setLines((l) => ({ ...l, receivers: l.receivers.filter((_, k) => k !== i) }))} aria-label={`${r.label} 빼기`}>✕</button>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <div className="mb-1 font-semibold">열람</div>
              <ul className="min-h-[34px] border border-line bg-panel">
                {lines.viewers.length === 0 && <li className="px-2 py-1 text-ink-2">없음</li>}
                {lines.viewers.map((v, i) => (
                  <li key={v.emp_no} className="flex items-center gap-2 border-b border-line-soft px-2 py-1 last:border-b-0">
                    <span className="min-w-0 flex-1 truncate" title={v.label}>{v.label}</span>
                    <button type="button" className="btn" onClick={() => setLines((l) => ({ ...l, viewers: l.viewers.filter((_, k) => k !== i) }))} aria-label={`${v.label} 빼기`}>✕</button>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </div>

      {/* 아래: 검증 결과 */}
      <div className="mt-2 border border-line bg-panel px-2 py-1" aria-live="polite">
        {vErr && <div className="text-danger" role="alert">{vErr}</div>}
        {valid?.items.length === 0 && !vErr && <div className="text-ink-2">검증 결과: 문제가 없습니다.</div>}
        {valid?.items.map((it, i) => (
          <div key={i} className={it.level === "막음" ? "text-danger" : it.level === "경고" ? "text-[#b36b00]" : "text-ink-2"}>
            <b>[{it.level}]</b> {it.message}
          </div>
        ))}
        {diff && <div className="mt-1 text-[12px] text-ink-2">{diff}</div>}
      </div>
      <div className="sr-only" role="status" aria-live="polite">{announce}</div>
      {announce && <div className="mt-1 text-[12px] text-ink-2" aria-hidden="true">{announce}</div>}
      {favDlg && <FavSaveDialog formSeq={ctx.formSeq} lines={lines} onClose={() => setFavDlg(false)} onSaved={() => notify("즐겨찾는 결재선에 추가했습니다.")} />}
    </Modal>
  );
}

// ---------------------------------------------------------------- 왼쪽 탭 `조직도`

function OrgTab({ check, askCheck, onAddStep, onAddRecv, onAddView, scopeLocked }: {
  check: Record<string, Check>; askCheck: (n: string[]) => Promise<void>;
  onAddStep: (r: EmpRow) => void; onAddRecv: (s: NonNullable<Sel>) => void; onAddView: (s: NonNullable<Sel>) => void; scopeLocked: boolean;
}) {
  const [nodes, setNodes] = useState<OrgNode[]>([]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [sel, setSel] = useState<Sel>(null);
  const [rows, setRows] = useState<EmpRow[]>([]);
  const [q, setQ] = useState("");
  const [err, setErr] = useState("");
  const dseq = useRef(0);

  useEffect(() => { get<{ nodes: OrgNode[] }>("org/tree").then((r) => setNodes(r.nodes)).catch((e) => setErr(errMsg(e))); }, []);
  const tree = useMemo(() => buildOrgTree(nodes), [nodes]);
  const lines = useMemo(() => visibleRows(tree, collapsed), [tree, collapsed]);

  const loadRows = useCallback((p: Promise<{ rows: EmpRow[] }>) => {
    const mine = ++dseq.current;
    p.then((r) => { if (mine === dseq.current) { setRows(r.rows); setErr(""); void askCheck(r.rows.map((x) => x.emp_no)); } })
      .catch((e) => { if (mine === dseq.current) { setRows([]); setErr(errMsg(e)); } });
  }, [askCheck]);

  const text = q.trim();
  useEffect(() => {
    if (text.length >= 2) {
      const t = setTimeout(() => loadRows(get(`org/search${qs({ q: text, limit: 50 })}`)), 250);
      return () => clearTimeout(t);
    }
    if (sel?.kind === "dept") loadRows(get(`org/members${qs({ dept: sel.node.dept_cd, sub: 1 })}`));
    else if (!sel) setRows([]);
  }, [text, sel, loadRows]); // eslint-disable-line react-hooks/exhaustive-deps

  const pickedEmp = sel?.kind === "emp" ? sel.row : null;
  const target: Sel = sel;
  const okRow = (r: EmpRow) => check[r.emp_no]?.ok !== false;

  return (
    <div className="flex h-full flex-col gap-1">
      <input className="inp" value={q} placeholder="이름, 부서, 이메일 검색" aria-label="이름, 부서, 이메일 검색" onChange={(e) => setQ(e.target.value)} />
      {err && <div className="text-danger" role="alert">{err}</div>}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-1 sm:grid-cols-2">
        <ul className="max-h-[220px] overflow-auto border border-line-soft" role="tree" aria-label="부서">
          {lines.map(({ node, depth }) => {
            const has = node.children.length > 0;
            const on = sel?.kind === "dept" && sel.node.dept_cd === node.dept_cd;
            return (
              <li key={node.dept_cd} role="treeitem" aria-selected={on} aria-expanded={has ? !collapsed.has(node.dept_cd) : undefined}
                className={`flex cursor-pointer items-center gap-1 py-[2px] pr-1 hover:bg-head ${on ? "bg-accent-soft font-semibold" : ""}`} style={{ paddingLeft: 4 + depth * 12 }}
                onClick={() => { setSel({ kind: "dept", node }); setQ(""); }}>
                <button type="button" className="w-4 text-ink-2" aria-label={collapsed.has(node.dept_cd) ? "펼치기" : "접기"} tabIndex={-1}
                  onClick={(e) => { e.stopPropagation(); if (!has) return; setCollapsed((c) => { const n = new Set(c); if (n.has(node.dept_cd)) n.delete(node.dept_cd); else n.add(node.dept_cd); return n; }); }}>
                  {has ? (collapsed.has(node.dept_cd) ? "▸" : "▾") : ""}
                </button>
                <span className="min-w-0 flex-1 truncate">{node.dept_name}</span>
                <span className="text-[11px] text-ink-2">{node.member_count ?? 0}</span>
              </li>
            );
          })}
        </ul>
        <ul className="max-h-[220px] overflow-auto border border-line-soft" role="listbox" aria-label="사원">
          {rows.length === 0 && <li className="px-2 py-2 text-ink-2">{text.length >= 2 ? "찾은 사람이 없습니다." : "부서를 고르거나 검색하세요."}</li>}
          {rows.map((r) => {
            const c = check[r.emp_no];
            const dim = !okRow(r);
            const on = pickedEmp?.emp_no === r.emp_no;
            return (
              <li key={r.emp_no} role="option" aria-selected={on} aria-disabled={dim} tabIndex={0}
                className={`cursor-pointer px-2 py-[3px] hover:bg-head ${on ? "bg-accent-soft" : ""} ${dim ? "opacity-50" : ""}`}
                onClick={() => { if (!dim) setSel({ kind: "emp", row: r }); }}
                onKeyDown={(e) => { if (dim) return; if (e.key === "Enter") { e.preventDefault(); const s: NonNullable<Sel> = { kind: "emp", row: r }; if (e.ctrlKey) onAddView(s); else if (e.shiftKey) onAddRecv(s); else onAddStep(r); } }}>
                <span className="font-semibold">{r.label}</span> <span className="text-[12px] text-ink-2">{r.dept_name}</span>
                {c?.absence && <span className="ml-1"><Badge tone="warn">부재 ~{c.absence.to_date.slice(5)}</Badge></span>}
                {dim && c?.reason && <span className="ml-1"><Badge tone="neutral">{c.reason}</Badge></span>}
              </li>
            );
          })}
        </ul>
      </div>
      <div className="flex flex-wrap gap-1">
        <button className="btn" disabled={!pickedEmp || scopeLocked} onClick={() => pickedEmp && onAddStep(pickedEmp)}>결재/협조에 담기 ▶</button>
        <button className="btn" disabled={!target} onClick={() => target && onAddRecv(target)}>수신에 담기 ▶</button>
        <button className="btn" disabled={!pickedEmp} onClick={() => target && onAddView(target)}>열람에 담기 ▶</button>
      </div>
      <p className="text-[11px] text-ink-2">부서 줄은 수신에만 담을 수 있습니다. 사원에서 Enter는 결재/협조, Shift+Enter는 수신, Ctrl+Enter는 열람에 담습니다.</p>
    </div>
  );
}

// ---------------------------------------------------------------- 왼쪽 탭 `결재선 불러오기`

function FavTab({ formSeq, secGrade, base, onApply }: { formSeq: number; secGrade: string; base: object; onApply: (p: FavPreview) => void }) {
  const { notify, confirm } = useDialogs();
  const [favs, setFavs] = useState<Fav[] | null>(null);
  const [pick, setPick] = useState<number | null>(null);
  const [prev, setPrev] = useState<FavPreview | null>(null);
  const [err, setErr] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState("");

  const reload = useCallback(() => get<{ rows: Fav[] }>(`al/my-fav-lines${qs({ form_seq: formSeq })}`).then((r) => setFavs(r.rows)).catch((e) => setErr(errMsg(e))), [formSeq]);
  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => {
    setPrev(null);
    if (pick === null) return;
    get<FavPreview>(`al/my-fav-lines/${pick}/preview${qs({ form_seq: formSeq, sec_grade: secGrade })}`).then(setPrev).catch((e) => setErr(errMsg(e)));
  }, [pick, formSeq, secGrade]);

  async function load() {
    if (pick === null) return;
    try { const p = await send<FavPreview>("POST", `al/my-fav-lines/${pick}/load`, base); onApply(p); } catch (e) { setErr(errMsg(e)); }
  }
  async function rename() {
    if (pick === null) return;
    try { await send("POST", `al/my-fav-lines/${pick}/rename`, { name: name.trim() }); setRenaming(false); await reload(); } catch (e) { setErr(errMsg(e)); }
  }
  async function del() {
    if (pick === null || !(await confirm("이 즐겨찾는 결재선을 지웁니다.", { ok: "지우기", danger: true }))) return;
    try { await send("DELETE", `al/my-fav-lines/${pick}`); setPick(null); await reload(); notify("지웠습니다."); } catch (e) { setErr(errMsg(e)); }
  }
  const cur = favs?.find((f) => f.fav_seq === pick);
  return (
    <div className="flex h-full flex-col gap-1">
      {err && <div className="text-danger" role="alert">{err}</div>}
      <ul className="max-h-[150px] overflow-auto border border-line-soft" role="listbox" aria-label="즐겨찾는 결재선">
        {favs && favs.length === 0 && <li className="px-2 py-2 text-ink-2">저장한 즐겨찾는 결재선이 없습니다.</li>}
        {(favs ?? []).map((f) => (
          <li key={f.fav_seq} role="option" aria-selected={pick === f.fav_seq} tabIndex={0} className={`cursor-pointer px-2 py-1 hover:bg-head ${pick === f.fav_seq ? "bg-accent-soft" : ""}`}
            onClick={() => setPick(f.fav_seq)} onKeyDown={(e) => { if (e.key === "Enter") setPick(f.fav_seq); }}>
            <span className="font-semibold">{f.fav_name}</span> <span className="text-[12px] text-ink-2">{f.form_name} · {f.items}칸</span>
            {f.stale_yn && <span className="ml-1"><Badge tone="warn" title={f.stale_note ?? undefined}>점검</Badge></span>}
          </li>
        ))}
      </ul>
      {prev && (
        <div className="max-h-[120px] overflow-auto border border-line-soft px-2 py-1 text-[12px]">
          {prev.approvals.map((a) => <div key={a.emp_no}>{a.order}. {a.line_kind} {a.label}{a.notes?.map((n, i) => <span key={i} className="ml-1 text-[#8a5a00]">· {n}</span>)}</div>)}
          {prev.receivers.length > 0 && <div>수신: {prev.receivers.map((r) => r.label).join(", ")}</div>}
          {prev.viewers.length > 0 && <div>열람: {prev.viewers.map((r) => r.label).join(", ")}</div>}
          {prev.removed.map((r, i) => <div key={i} className="text-danger">뺌: {r.saved_label ?? r.emp_no ?? r.dept_cd} ({r.reason})</div>)}
        </div>
      )}
      {renaming ? (
        <div className="flex gap-1"><input className="inp" value={name} maxLength={50} aria-label="새 이름" onChange={(e) => setName(e.target.value)} /><button className="btn btn-primary" disabled={!name.trim()} onClick={() => void rename()}>확인</button><button className="btn" onClick={() => setRenaming(false)}>취소</button></div>
      ) : (
        <div className="flex flex-wrap gap-1">
          <button className="btn btn-primary" disabled={pick === null} onClick={() => void load()}>불러오기</button>
          <button className="btn" disabled={pick === null} onClick={() => { setName(cur?.fav_name ?? ""); setRenaming(true); }}>이름 바꾸기</button>
          <button className="btn btn-danger" disabled={pick === null} onClick={() => void del()}>지우기</button>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- + 즐겨찾는 결재선에 추가

function FavSaveDialog({ formSeq, lines, onClose, onSaved }: { formSeq: number; lines: LineSet; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState("");
  const [thisForm, setThisForm] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true); setErr("");
    const items = [
      ...lines.steps.map((s) => ({ line_kind: s.line_kind, emp_no: s.emp_no })),
      ...lines.receivers.map((r) => ({ line_kind: "수신", ...(r.kind === "부서" ? { dept_cd: r.dept_cd } : { emp_no: r.emp_no }) })),
      ...lines.viewers.map((v) => ({ line_kind: "열람", emp_no: v.emp_no })),
    ];
    try { await send("POST", "al/my-fav-lines", { name: name.trim(), form_seq: thisForm ? formSeq : undefined, items }); onSaved(); onClose(); } catch (e) { setErr(errMsg(e)); setBusy(false); }
  }
  return (
    <Modal title="즐겨찾는 결재선에 추가" onClose={onClose} width={380}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" disabled={busy || !name.trim()} onClick={() => void save()}>저장</button></>}>
      <label className="mb-2 block"><span className="lbl req mb-1 block">이름</span><input className="inp" autoFocus maxLength={50} value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label className="flex items-center gap-1"><input type="checkbox" checked={thisForm} onChange={(e) => setThisForm(e.target.checked)} />이 양식에서만 보임</label>
      {err && <div className="mt-2 text-danger" role="alert">{err}</div>}
    </Modal>
  );
}
