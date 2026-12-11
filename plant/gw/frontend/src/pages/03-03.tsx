// 03-03 새 결재 작성 — 양식 고르기 → 본문 입력 → 결재선 지정(02-07) → 임시저장 → 결재상신(03-05)(03 5.3절).
// 연동 임시저장(ERP에서 온 것)은 양식·본문·제목·등급·출처가 잠기고 위에 띠를 보인다.
import { get, serverNow, useAuth, useDialogs, Modal } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { AttachList } from "../approval/AttachList";
import { BodyEditor, fitBody, previewAmount, type Tpl } from "../approval/BodyEditor";
import { BodyView } from "../approval/BodyView";
import { fieldErrors, isConflict, send, type FieldErr } from "../approval/http";
import { LinePicker, suggestToLines, type PickerCtx } from "../approval/LinePicker";
import { LineTable } from "../approval/LineTable";
import { OpinionDialog, type CommentDefaults } from "../approval/OpinionDialog";
import { REF_MAX, RefPicker } from "../approval/RefPicker";
import type { Attach, Body, LineSet, SuggestResp } from "../approval/types";
import { toLinesPayload } from "../approval/types";
import { errMsg, fmtDateTime, qs } from "../lib/format";
import { EmpSearchBox } from "../parts/EmpSearchBox";
import { useGwData } from "../shell/GwData";

interface FormDef {
  form_seq: number; form_name: string; doc_type?: string; default_grade: string; default_grade_name: string; title_editable: boolean;
  edit_scope: string; amount_src: string | null; allow_copy: boolean; guide_text: string | null; title_default: string; tpl: Tpl;
}
interface Draft {
  doc_seq: number; row_ver: number; origin_kind: string; form_seq: number; form_name: string; title: string; sec_grade: string; data_origin: string;
  pjt_no: string | null; pjt_pm_emp_no: string | null; amount: number | null; attach_group_seq: number | null; saved_at: string; body: Body;
  lines: { approvals: { order: number; line_kind: string; emp_no: string; fixed_yn?: boolean; final_auth_yn?: boolean; added_yn?: boolean }[]; receivers: { kind: string; emp_no?: string | null; dept_cd?: string | null }[]; viewers: { emp_no: string }[] };
  refs: number[]; attach: Attach[]; usable: boolean; unusable_reason: string | null; submit_deadline?: string | null;
  /** `refs`와 같은 순서. 못 보는 문서는 `viewable:false`, `label`은 "참조문서 (열람 권한 없음)"(제목은 없다) */
  ref_docs: { doc_seq: number; viewable: boolean; doc_id: string | null; doc_no: string | null; form_name: string; title: string | null; status: string | null; drafter_label: string | null; label: string }[];
  /** 연동 임시저장의 ERP 문서 정보(연동 띠). 일반 문서는 null */
  erp: ErpStrip | null;
  comment_defaults?: CommentDefaults;
}
interface ErpStrip {
  draft_no: string; status: string; doc_kind_cd: string | null; doc_kind_name: string | null; erp_doc_no: string | null; appr_round: number | null;
  amount: number | string | null; expires_at: string | null; submit_deadline: string | null;
}
interface Code { code: string; name: string }
type RefItem = { doc_seq: number; label: string; form_name?: string; doc_id?: string | null; status?: string | null; locked?: boolean };

const EMPTY_LINES: LineSet = { steps: [], receivers: [], viewers: [] };
const gradeLevel = (codes: Code[], code: string) => codes.findIndex((c) => c.code === code);

export default function Compose() {
  const { docSeq: docSeqParam } = useParams();
  const [sp] = useSearchParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const { notify, confirm } = useDialogs();
  const { reloadCounts } = useGwData();

  const [forms, setForms] = useState<{ form_seq: number; form_name: string; guide_text: string | null }[]>([]);
  const [grades, setGrades] = useState<Code[]>([]);
  const [origins, setOrigins] = useState<Code[]>([]);
  const [def, setDef] = useState<FormDef | null>(null);
  const [formSeq, setFormSeq] = useState<number | null>(null);
  const [docSeq, setDocSeq] = useState<number | null>(null);
  const [rowVer, setRowVer] = useState<number | null>(null);
  const [kind, setKind] = useState<"일반" | "연동">("일반");
  const [formName, setFormName] = useState("");
  const [title, setTitle] = useState("");
  const [grade, setGrade] = useState("");
  const [dataOrigin, setDataOrigin] = useState("");
  const [pjtNo, setPjtNo] = useState("");
  const [pjtPm, setPjtPm] = useState<{ emp_no: string; label: string } | null>(null);
  const [body, setBody] = useState<Body | null>(null);
  const [bodyKey, setBodyKey] = useState(0);
  const [lines, setLines] = useState<LineSet>(EMPTY_LINES);
  const [touched, setTouched] = useState(false);
  const [refs, setRefs] = useState<RefItem[]>([]);
  const [attach, setAttach] = useState<Attach[]>([]);
  const [draftAmount, setDraftAmount] = useState<number | null>(null);
  const [usable, setUsable] = useState(true);
  const [whyNot, setWhyNot] = useState<string | null>(null);
  const [deadline, setDeadline] = useState<string | null>(null);
  const [erpInfo, setErpInfo] = useState<ErpStrip | null>(null);
  const [cmtDef, setCmtDef] = useState<CommentDefaults | undefined>(undefined);
  const [errors, setErrors] = useState<FieldErr[]>([]);
  const [banner, setBanner] = useState("");
  const [loading, setLoading] = useState(!!docSeqParam);
  const [busy, setBusy] = useState(false);
  const [dlg, setDlg] = useState<null | "line" | "ref" | "submit" | "preview">(null);
  const [submitInfo, setSubmitInfo] = useState<React.ReactNode>(null);
  const [now, setNow] = useState(() => serverNow().getTime()); // 서버 기준의 지금(만료 시각이 시연 기준일로 옮겨져 있다)
  const justCreated = useRef<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const loadedFor = useRef<string>("");

  const erp = kind === "연동";
  const drafterLabel = `${user?.emp_nm ?? user?.name ?? ""}${typeof user?.rank_nm === "string" ? ` ${user.rank_nm}` : ""}`;
  const drafterDept = user?.dept_nm ?? "";
  const amount = erp ? draftAmount : def && body ? previewAmount(def.amount_src, def.tpl, body) : null;
  const gradeName = grades.find((g) => g.code === grade)?.name ?? def?.default_grade_name ?? "";

  // ---------------------------------------------------------------- 처음 읽기
  useEffect(() => {
    get<{ forms: typeof forms; comment_defaults?: CommentDefaults }>("ap/forms").then((r) => { setForms(r.forms); setCmtDef((c) => c ?? r.comment_defaults); }).catch((e) => setBanner(errMsg(e)));
    get<Code[]>("sy/codes/1508").then(setGrades).catch(() => {});
    get<Code[]>("sy/codes/1509").then(setOrigins).catch(() => {});
  }, []);
  useEffect(() => { const t = setInterval(() => setNow(serverNow().getTime()), 30_000); return () => clearInterval(t); }, []);

  /** 저장된 결재선에 이름·부서를 붙인다(저장본에는 사번만 있다). */
  const hydrateLines = useCallback(async (d: Draft["lines"]): Promise<LineSet> => {
    const nos = [...d.approvals.map((a) => a.emp_no), ...d.receivers.map((r) => r.emp_no).filter(Boolean) as string[], ...d.viewers.map((v) => v.emp_no)];
    let info = new Map<string, { label: string; dept_name?: string | null }>();
    if (nos.length) {
      try { const r = await send<{ rows: { emp_no: string; label: string; dept_name?: string | null }[] }>("POST", "al/line/emp-check", { emp_nos: nos }); info = new Map(r.rows.map((x) => [x.emp_no, x])); } catch { /* 이름 없이 보인다 */ }
    }
    let depts = new Map<string, string>();
    if (d.receivers.some((r) => r.dept_cd)) {
      try { const t = await get<{ nodes: { dept_cd: string; dept_name: string }[] }>("org/tree"); depts = new Map(t.nodes.map((n) => [n.dept_cd, n.dept_name])); } catch { /* */ }
    }
    return {
      steps: d.approvals.map((a) => ({
        emp_no: a.emp_no, line_kind: a.line_kind as "결재" | "협조", label: info.get(a.emp_no)?.label ?? a.emp_no, dept_name: info.get(a.emp_no)?.dept_name, fixed: !!a.fixed_yn,
        tags: [a.fixed_yn ? "고정" : "", a.final_auth_yn ? "전결" : "", a.added_yn ? "추가" : ""].filter(Boolean),
      })),
      receivers: d.receivers.map((r) => ({ kind: (r.kind === "부서" ? "부서" : "사원") as "사원" | "부서", emp_no: r.emp_no, dept_cd: r.dept_cd, label: r.dept_cd ? depts.get(r.dept_cd) ?? r.dept_cd : info.get(r.emp_no ?? "")?.label ?? r.emp_no ?? "" })),
      viewers: d.viewers.map((v) => ({ emp_no: v.emp_no, label: info.get(v.emp_no)?.label ?? v.emp_no })),
    };
  }, []);

  const selectForm = useCallback(async (seq: number, keepDoc = false) => {
    setBanner(""); setErrors([]);
    try {
      const f = await get<FormDef>(`ap/forms/${seq}`);
      setDef(f); setFormSeq(seq); setFormName(f.form_name);
      setTitle(f.title_default); setGrade(f.default_grade);
      setBody(fitBody(f.tpl, null)); setBodyKey((k) => k + 1);
      setTouched(false);
      const s = await get<SuggestResp>(`ap/forms/${seq}/suggest`);
      setLines(suggestToLines(s));
      if (!keepDoc) { setDocSeq(null); setRowVer(null); setAttach([]); setRefs([]); }
    } catch (e) { setBanner(errMsg(e)); }
  }, []);

  // 처음 데이터가 온 뒤, 기본 출처(자사)를 정한다.
  useEffect(() => { if (!dataOrigin && origins.length) setDataOrigin(origins.find((o) => o.name === "자사")?.code ?? origins[0].code); }, [origins, dataOrigin]);

  // 주소가 바뀌면 읽는다: 임시저장 이어 쓰기 / `?form=` 양식 고른 채 열기.
  useEffect(() => {
    const key = `${docSeqParam ?? ""}|${sp.get("form") ?? ""}`;
    if (loadedFor.current === key) return;
    loadedFor.current = key;
    if (docSeqParam) {
      const seq = Number(docSeqParam);
      if (justCreated.current === seq) { justCreated.current = null; setLoading(false); return; } // 방금 우리가 만든 문서
      setLoading(true);
      (async () => {
        try {
          const d = await get<Draft>(`ap/drafts/${seq}`);
          setDocSeq(d.doc_seq); setRowVer(d.row_ver); setKind(d.origin_kind === "연동" ? "연동" : "일반");
          setFormSeq(d.form_seq); setFormName(d.form_name); setTitle(d.title); setGrade(d.sec_grade); setDataOrigin(d.data_origin);
          setPjtNo(d.pjt_no ?? ""); setPjtPm(d.pjt_pm_emp_no ? { emp_no: d.pjt_pm_emp_no, label: d.pjt_pm_emp_no } : null);
          setAttach(d.attach ?? []); setDraftAmount(d.amount); setUsable(d.usable); setWhyNot(d.unusable_reason); setDeadline(d.submit_deadline ?? null);
          setErpInfo(d.erp ?? null); if (d.comment_defaults) setCmtDef(d.comment_defaults);
          setBody(d.body); setBodyKey((k) => k + 1);
          setLines(await hydrateLines(d.lines)); setTouched(true);
          // 제목·이름표는 서버가 `ref_docs`로 준다. 못 보는 문서는 잠금 문구와 양식 이름표만 온다.
          const info = new Map((d.ref_docs ?? []).map((x) => [x.doc_seq, x]));
          setRefs(d.refs.map((s) => { const x = info.get(s); return x ? { doc_seq: s, label: x.label, form_name: x.form_name, doc_id: x.doc_id, status: x.status, locked: !x.viewable } : { doc_seq: s, label: `참조문서 (문서 ${s})`, locked: true }; }));
          if (d.origin_kind !== "연동") {
            try {
              const f = await get<FormDef>(`ap/forms/${d.form_seq}`);
              setDef(f); setBody(fitBody(f.tpl, d.body));
            } catch (e) { setUsable(false); setWhyNot(errMsg(e)); }
          } else setDef(null);
        } catch (e) { setBanner(errMsg(e)); } finally { setLoading(false); }
      })();
      return;
    }
    // 새 작성: 앞 문서의 내용을 모두 비운다(같은 화면 안에서 `새 결재 작성`을 다시 눌렀을 때).
    setDef(null); setFormSeq(null); setDocSeq(null); setRowVer(null); setKind("일반"); setFormName(""); setTitle(""); setGrade(""); setPjtNo(""); setPjtPm(null);
    setBody(null); setLines(EMPTY_LINES); setTouched(false); setRefs([]); setAttach([]); setDraftAmount(null); setUsable(true); setWhyNot(null); setDeadline(null); setErpInfo(null);
    setErrors([]); setBanner("");
    const f = sp.get("form");
    if (f && Number(f)) void selectForm(Number(f));
  }, [docSeqParam, sp, selectForm, hydrateLines]);

  // 결재선을 직접 고치지 않았으면 금액·등급·프로젝트가 바뀔 때 추천을 다시 받는다(전결 구간이 달라질 수 있다).
  const sugKey = `${formSeq}|${amount}|${grade}|${pjtNo}|${pjtPm?.emp_no ?? ""}`;
  useEffect(() => {
    if (!formSeq || !def || erp || touched || loading) return;
    const t = setTimeout(() => {
      get<SuggestResp>(`ap/forms/${formSeq}/suggest${qs({ pjt_no: pjtNo, pjt_pm_emp_no: pjtPm?.emp_no, sec_grade: grade, amount })}`).then((s) => setLines(suggestToLines(s))).catch(() => {});
    }, 600);
    return () => clearTimeout(t);
  }, [sugKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------------------------------------------------------------- 저장
  const payload = () => (erp
    ? { lines: toLinesPayload(lines), refs: refs.map((r) => r.doc_seq) }
    : { form_seq: formSeq, title: title.trim(), body, sec_grade: grade, data_origin: dataOrigin, pjt_no: pjtNo.trim() || undefined, pjt_pm_emp_no: pjtPm?.emp_no,
        lines: toLinesPayload(lines), refs: refs.map((r) => r.doc_seq) });

  /** 저장한다. 성공하면 {doc_seq, row_ver}, 실패하면 null(문구는 화면에 보인다). */
  async function save(): Promise<{ doc_seq: number; row_ver: number } | null> {
    setBanner(""); setErrors([]);
    try {
      let r: { doc_seq: number; row_ver: number };
      if (docSeq === null) {
        r = await send("POST", "ap/drafts", payload());
        justCreated.current = r.doc_seq;
        setDocSeq(r.doc_seq);
        navigate(`/approval/compose/${r.doc_seq}`, { replace: true });
      } else {
        r = await send("PUT", `ap/drafts/${docSeq}`, payload(), { ifMatch: rowVer ?? 0 });
      }
      setRowVer(r.row_ver);
      reloadCounts();
      return r;
    } catch (e) {
      if (isConflict(e)) setBanner("다른 곳에서 이 문서를 먼저 고쳤습니다. 화면을 다시 열어 주세요.");
      else { setBanner(errMsg(e)); setErrors(fieldErrors(e)); }
      return null;
    }
  }
  async function saveDraft() {
    setBusy(true);
    const r = await save();
    setBusy(false);
    if (r) notify("임시저장했습니다.");
  }

  async function remove() {
    if (docSeq === null) { navigate("/approval/"); return; }
    if (!(await confirm("이 임시저장 문서를 지웁니다.", { ok: "삭제", danger: true }))) return;
    try { await send("DELETE", `ap/drafts/${docSeq}`); reloadCounts(); navigate("/approval/box/임시저장"); } catch (e) { setBanner(errMsg(e)); }
  }

  // ---------------------------------------------------------------- 상신
  async function openSubmit() {
    if (!title.trim() && !erp) { setBanner("제목을 입력하세요."); return; }
    setBusy(true);
    const r = await save();
    if (!r) { setBusy(false); return; }
    // 결재선 요약과 검증 경고(03 5.5절 `상신`)
    let info: React.ReactNode = null;
    try {
      const v = await send<{ items: { level: string; message: string }[]; final_auth_order?: number | null }>("POST", "al/line/validate", {
        form_seq: formSeq, amount: amount ?? undefined, sec_grade: grade, pjt_no: pjtNo || undefined, pjt_pm_emp_no: pjtPm?.emp_no, lines: toLinesPayload(lines) });
      const deleg = lines.steps.filter((s) => s.tags?.some((t) => t.startsWith("부재")));
      info = (
        <div>
          <div>결재선 {lines.steps.length}칸{v.final_auth_order ? ` · 전결 단계 ${v.final_auth_order}번째` : ""}{deleg.length ? ` · 대결 예고 ${deleg.map((s) => s.label.replace(/\(.+\)$/, "")).join(", ")}` : ""}</div>
          {v.items.filter((i) => i.level !== "막음").map((i, k) => <div key={k} className="text-[#8a5a00]">[{i.level}] {i.message}</div>)}
        </div>
      );
    } catch { /* 요약 없이 연다. 상신 때 서버가 다시 검증한다 */ }
    setSubmitInfo(info);
    setBusy(false);
    setDlg("submit");
  }
  async function submit(comment: string) {
    if (docSeq === null || rowVer === null) return;
    try {
      const r = await send<{ doc_id: string }>("POST", `ap/drafts/${docSeq}/submit`, { comment }, { ifMatch: rowVer });
      notify(erp ? "ERP정보가 상신되었습니다." : "결재가 상신되었습니다.");
      reloadCounts();
      navigate(`/approval/docs/${encodeURIComponent(r.doc_id)}`, { replace: true });
    } catch (e) {
      if (isConflict(e)) throw new Error("다른 곳에서 이 문서를 먼저 고쳤습니다. 화면을 다시 열어 주세요.");
      setErrors(fieldErrors(e));
      throw e;
    }
  }

  // ---------------------------------------------------------------- 첨부
  async function upload(list: FileList | null) {
    if (!list || list.length === 0) return;
    setBusy(true);
    try {
      let seq = docSeq;
      if (seq === null) { const r = await save(); if (!r) return; seq = r.doc_seq; }
      const form = new FormData();
      Array.from(list).forEach((f) => form.append("files", f));
      const r = await send<{ attachments: Attach[]; warnings?: { message?: string }[] | string[] }>("POST", `ap/drafts/${seq}/files`, undefined, { form });
      setAttach(r.attachments);
      (r.warnings ?? []).forEach((w) => notify(typeof w === "string" ? w : w.message ?? "", "info"));
    } catch (e) { setBanner(errMsg(e)); } finally { setBusy(false); if (fileInput.current) fileInput.current.value = ""; }
  }
  async function dropFile(a: Attach) {
    if (docSeq === null) return;
    try { const r = await send<{ attachments: Attach[] }>("DELETE", `ap/drafts/${docSeq}/files/${a.serl}`); setAttach(r.attachments); } catch (e) { setBanner(errMsg(e)); }
  }

  async function changeForm(seq: number) {
    if (seq === formSeq) return;
    if (formSeq !== null && !(await confirm("본문과 결재선이 새 양식으로 바뀝니다."))) return;
    await selectForm(seq, true);
  }

  // ---------------------------------------------------------------- 그리기
  const pickerCtx: PickerCtx | null = def && formSeq ? {
    formSeq, formName: def.form_name, amount, secGrade: grade, secGradeName: gradeName, pjtNo, pjtPmEmpNo: pjtPm?.emp_no ?? "", drafterLabel, drafterDept } : null;
  const gradeOptions = useMemo(() => {
    const min = def ? gradeLevel(grades, def.default_grade) : 0;
    return grades.filter((_, i) => i >= Math.max(min, 0));
  }, [grades, def]);
  const left = deadline ? Math.floor((new Date(deadline).getTime() - now) / 60000) : null;
  const expired = erp && (!usable || (left !== null && left <= 0));
  const recvText = [...lines.receivers.map((r) => r.label), ...lines.viewers.map((v) => v.label)].join(", ");

  if (loading) return <div className="p-4 text-ink-2" data-screen="03-03">불러오는 중입니다.</div>;

  return (
    <div className="p-3" data-screen="03-03">
      <div className="mb-2 flex flex-wrap items-center gap-1">
        <h1 className="mr-auto text-[15px] font-semibold">새 결재 작성</h1>
        <button className="btn btn-primary" disabled={busy || !formSeq || expired} onClick={() => void openSubmit()}>결재상신</button>
        <button className="btn" disabled={busy || !formSeq} onClick={() => void saveDraft()}>임시저장</button>
        <button className="btn" disabled={!body} onClick={() => setDlg("preview")}>미리보기</button>
        <button className="btn btn-danger" disabled={busy || docSeq === null} onClick={() => void remove()}>삭제</button>
        <button className="btn" onClick={() => navigate("/approval/box/임시저장")}>목록</button>
      </div>

      {erp && (
        <div className={`mb-2 border px-3 py-2 ${expired ? "border-danger bg-danger-soft text-danger" : "border-[#ecd9a0] bg-warn-soft"}`} role={expired ? "alert" : "status"}>
          {expired ? <>상신할 수 없습니다. ERP에서 다시 [결재상신]하십시오{whyNot ? ` (${whyNot})` : ""}</> : (
            <>ERP 문서 · 연동 양식 {formName}
              {erpInfo?.doc_kind_name ? ` · ${erpInfo.doc_kind_name}` : ""}{erpInfo?.erp_doc_no ? ` · ERP 문서번호 ${erpInfo.erp_doc_no}` : ""}
              {erpInfo?.appr_round ? ` · 상신 ${erpInfo.appr_round}회차` : ""}{erpInfo?.amount != null && erpInfo.amount !== "" ? ` · 금액 ${Number(erpInfo.amount).toLocaleString("ko-KR")}원` : ""}
              {deadline ? ` · 상신 마감 ${fmtDateTime(deadline)}까지${left !== null ? ` (남은 시간 ${left}분)` : ""}` : ""}
              {left !== null && left < 5 && <b className="ml-2">곧 상신할 수 없게 됩니다</b>}</>
          )}
        </div>
      )}
      {!erp && !usable && whyNot && <div className="mb-2 border border-danger bg-danger-soft px-3 py-2 text-danger" role="alert">{whyNot}</div>}
      {banner && <div className="mb-2 border border-danger bg-danger-soft px-3 py-2 text-danger" role="alert">{banner}</div>}
      {def?.guide_text && <div className="mb-2 border border-line bg-panel px-3 py-2 text-ink-2">{def.guide_text}</div>}

      <div className="space-y-2">
        <Row label="기안자"><input className="inp is-ro" readOnly value={`${drafterLabel} (${drafterDept})`} aria-label="기안자" /></Row>
        <Row label="문서 종류"><select className="inp w-[160px]" disabled aria-label="문서 종류"><option>BASIC</option></select></Row>
        <Row label="양식 선택" required>
          {erp ? <input className="inp is-ro" readOnly value={formName} aria-label="양식" /> : (
            <select className="inp w-[260px]" value={formSeq ?? ""} aria-label="양식 선택" onChange={(e) => void changeForm(Number(e.target.value))}>
              <option value="" disabled>양식을 고르세요</option>
              {forms.map((f) => <option key={f.form_seq} value={f.form_seq}>{f.form_name}</option>)}
            </select>
          )}
        </Row>
        {formSeq !== null && (
          <>
            <Row label="제목" required>
              <input className="inp" maxLength={200} value={title} readOnly={erp || (def ? !def.title_editable : false)} aria-label="제목"
                onChange={(e) => setTitle(e.target.value)} />
            </Row>
            <Row label="결재선">
              <div className="flex flex-wrap items-start gap-2">
                <div className="min-w-0 flex-1"><LineTable drafter={drafterLabel} dept={drafterDept} lines={lines} /></div>
                <button className="btn" disabled={!pickerCtx && !erp} onClick={() => setDlg("line")} aria-label="결재선 지정">👤 결재선 지정</button>
              </div>
            </Row>
            <Row label="열람 / 수신자"><input className="inp cursor-pointer" readOnly value={recvText} placeholder="없음" aria-label="열람 / 수신자" onClick={() => setDlg("line")} /></Row>
            <Row label="첨부파일">
              <div className="space-y-1">
                <input ref={fileInput} type="file" multiple className="text-[12px]" aria-label="파일선택" disabled={busy || expired} onChange={(e) => void upload(e.target.files)} />
                <AttachList items={attach} onDelete={(a) => void dropFile(a)} empty="첨부한 파일이 없습니다." />
              </div>
            </Row>
            <Row label="참조문서">
              <div className="space-y-1">
                <button className="btn" disabled={refs.length >= REF_MAX} onClick={() => setDlg("ref")}>참조문서</button>
                {refs.length > 0 && (
                  <ul className="border border-line bg-panel">
                    {refs.map((r) => (
                      <li key={r.doc_seq} className="flex flex-wrap items-center gap-2 border-b border-line-soft px-2 py-1 last:border-b-0">
                        {r.form_name && <span className="whitespace-nowrap rounded-sm border border-line px-1 text-[11px] text-ink-2">{r.form_name}</span>}
                        <span className={`min-w-0 flex-1 break-all ${r.locked ? "text-ink-2" : ""}`}>{r.locked && <span aria-hidden="true">🔒 </span>}{r.label}</span>
                        <span className="text-[12px] text-ink-2">{[r.doc_id, r.status].filter(Boolean).join(" · ")}</span>
                        <button className="btn" onClick={() => setRefs((x) => x.filter((y) => y.doc_seq !== r.doc_seq))} aria-label={`${r.label} 빼기`}>✕</button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </Row>
            <Row label="문서 정보">
              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                <label className="flex items-center gap-2"><span className="lbl req w-[120px] shrink-0">등급</span>
                  <select className="inp" value={grade} disabled={erp} onChange={(e) => setGrade(e.target.value)}>{(erp ? grades : gradeOptions).map((g) => <option key={g.code} value={g.code}>{g.name}</option>)}</select>
                </label>
                <label className="flex items-center gap-2"><span className="lbl req w-[120px] shrink-0">출처</span>
                  <select className="inp" value={dataOrigin} disabled={erp} onChange={(e) => setDataOrigin(e.target.value)}>{origins.map((g) => <option key={g.code} value={g.code}>{g.name}</option>)}</select>
                </label>
                {!erp && (
                  <>
                    <label className="flex items-center gap-2"><span className="lbl w-[120px] shrink-0">관련 프로젝트번호</span><input className="inp" maxLength={20} value={pjtNo} onChange={(e) => { setPjtNo(e.target.value); if (!e.target.value) setPjtPm(null); }} /></label>
                    {pjtNo.trim() && (
                      <div className="flex items-center gap-2"><span className="lbl w-[120px] shrink-0">프로젝트 PM</span>
                        {pjtPm ? <span>{pjtPm.label}<button className="btn ml-2" onClick={() => setPjtPm(null)}>지우기</button></span> : <div className="min-w-0 flex-1"><EmpSearchBox onPick={(e) => setPjtPm({ emp_no: e.emp_no, label: e.label })} /></div>}
                      </div>
                    )}
                  </>
                )}
                {(erp ? draftAmount !== null : def?.amount_src) && (
                  <label className="flex items-center gap-2"><span className="lbl w-[120px] shrink-0">결재 금액</span><input className="inp num is-ro" readOnly value={amount === null ? "" : amount.toLocaleString("ko-KR")} /></label>
                )}
              </div>
            </Row>
            <Row label="본문">
              {body && (erp || !def
                ? <BodyView body={body} />
                : <BodyEditor key={bodyKey} tpl={def.tpl} body={body} onChange={setBody} errors={errors} disabled={expired} />)}
            </Row>
          </>
        )}
      </div>

      {dlg === "line" && (pickerCtx ?? erp) && (
        <LinePicker ctx={pickerCtx ?? { formSeq: formSeq ?? 0, formName, amount, secGrade: grade, secGradeName: gradeName, pjtNo, pjtPmEmpNo: pjtPm?.emp_no ?? "", drafterLabel, drafterDept }}
          initial={lines.steps.length || lines.receivers.length || lines.viewers.length || touched ? lines : null}
          onConfirm={(l) => { setLines(l); setTouched(true); }} onClose={() => setDlg(null)} />
      )}
      {dlg === "ref" && <RefPicker chosen={refs.map((r) => r.doc_seq)} onClose={() => setDlg(null)}
        onPick={(rows) => setRefs((x) => [...x, ...rows.map((r) => ({ doc_seq: r.doc_seq, label: r.title, form_name: r.form_name, doc_id: r.doc_id, status: r.status }))])} />}
      {dlg === "submit" && <OpinionDialog kind="상신" defaults={cmtDef} info={submitInfo} onSubmit={(c) => submit(c)} onClose={() => setDlg(null)} />}
      {dlg === "preview" && body && (
        <Modal title="미리보기" onClose={() => setDlg(null)} width={820} footer={<button className="btn" onClick={() => setDlg(null)}>닫기</button>}>
          <h2 className="mb-1 text-[16px] font-semibold">{title}</h2>
          <p className="mb-2 text-[12px] text-ink-2">{formName} · 문서번호 : 미부여 · {gradeName}</p>
          <div className="mb-3"><LineTable drafter={drafterLabel} dept={drafterDept} lines={lines} /></div>
          <BodyView body={body} />
        </Modal>
      )}
    </div>
  );
}

function Row({ label, required, children }: { label: string; required?: boolean; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 sm:flex-row sm:items-start sm:gap-3">
      <span className={`lbl sm:w-[110px] sm:shrink-0 sm:pt-[3px] ${required ? "req" : ""}`}>{label}</span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
