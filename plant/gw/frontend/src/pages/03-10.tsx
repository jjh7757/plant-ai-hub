// 03-10 개인문서함 — 묶음 만들기·이름 바꾸기·지우기, 묶음의 문서, 문서 담기·빼기(03 5.10절).
// 묶음은 본인만 본다. 내가 기안한 문서만 담을 수 있고(서버가 막는다), 묶음은 문서의 열람 권한과 관계없다.
import { get, Modal, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { DocRows } from "../approval/DocRows";
import { send } from "../approval/http";
import type { BoxPage, BoxRow } from "../approval/types";
import { errMsg, fmtDateTime, qs } from "../lib/format";
import { Pager } from "../parts/Pager";
import { StatusBadge } from "../parts/StatusBadge";
import { useGwData } from "../shell/GwData";

interface Folder { folder_seq: number; name: string; show_progress_yn: boolean; show_done_yn: boolean; auto_form_seqs: number[]; sort_order: number; doc_count: number }
interface FolderDoc { doc_id: string; badge?: string | null; title: string; form_name: string; doc_no?: string | null; status: string; added_kind?: string | null; added_at?: string | null }
interface Form { form_seq: number; form_name: string }

const NAME_MAX = 50;
const FOLDER_MAX = 20;

export default function PersonalFolders() {
  const { notify, confirm } = useDialogs();
  const { reloadCounts } = useGwData();
  const [folders, setFolders] = useState<Folder[]>([]);
  const [forms, setForms] = useState<Form[]>([]);
  const [sel, setSel] = useState<number | "new" | null>(null);
  const [name, setName] = useState("");
  const [showProgress, setShowProgress] = useState(true);
  const [showDone, setShowDone] = useState(true);
  const [autoForms, setAutoForms] = useState<number[]>([]);
  const [order, setOrder] = useState("");
  const [docs, setDocs] = useState<FolderDoc[]>([]);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);

  const loadFolders = useCallback(async () => {
    try { const r = await get<{ folders: Folder[] }>("ap/folders"); setFolders(r.folders); return r.folders; } catch (e) { setErr(errMsg(e)); return []; }
  }, []);
  useEffect(() => {
    void loadFolders();
    get<{ forms: Form[] }>("ap/forms").then((r) => setForms(r.forms)).catch(() => {});
  }, [loadFolders]);

  const loadDocs = useCallback(async (id: number) => {
    try { const r = await get<{ docs: FolderDoc[] }>(`ap/folders/${id}/docs`); setDocs(r.docs); setChecked(new Set()); } catch (e) { setErr(errMsg(e)); }
  }, []);

  function pick(f: Folder) {
    setSel(f.folder_seq); setErr("");
    setName(f.name); setShowProgress(f.show_progress_yn); setShowDone(f.show_done_yn); setAutoForms(f.auto_form_seqs ?? []); setOrder(String(f.sort_order ?? ""));
    void loadDocs(f.folder_seq);
  }
  function startNew() {
    setSel("new"); setErr(""); setName(""); setShowProgress(true); setShowDone(true); setAutoForms([]); setOrder(""); setDocs([]); setChecked(new Set());
  }

  async function save() {
    setBusy(true); setErr("");
    try {
      let apply = false;
      if (autoForms.length > 0) apply = await confirm("이미 상신한 문서에도 적용할까요?", { ok: "적용" });
      const body = { name: name.trim(), show_progress_yn: showProgress, show_done_yn: showDone, auto_form_seqs: autoForms, sort_order: order.trim() ? Number(order) : undefined, apply_existing: apply };
      const r = sel === "new" ? await send<Folder>("POST", "ap/folders", body) : await send<Folder>("PUT", `ap/folders/${sel}`, body);
      const list = await loadFolders();
      reloadCounts();
      notify("저장했습니다.");
      const mine = list.find((f) => f.folder_seq === r.folder_seq);
      if (mine) pick(mine);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }
  async function remove() {
    if (typeof sel !== "number") return;
    if (!(await confirm("묶음을 지웁니다. 담긴 문서는 지워지지 않습니다.", { ok: "삭제", danger: true }))) return;
    try { await send("DELETE", `ap/folders/${sel}`); setSel(null); setDocs([]); await loadFolders(); reloadCounts(); notify("묶음을 지웠습니다."); } catch (e) { setErr(errMsg(e)); }
  }
  async function takeOut() {
    if (typeof sel !== "number" || checked.size === 0) return;
    try {
      await send("DELETE", `ap/folders/${sel}/docs?${[...checked].map((d) => `doc_id=${encodeURIComponent(d)}`).join("&")}`);
      await loadDocs(sel); await loadFolders(); reloadCounts();
    } catch (e) { setErr(errMsg(e)); }
  }
  const toggleForm = (seq: number) => setAutoForms((a) => (a.includes(seq) ? a.filter((x) => x !== seq) : [...a, seq]));
  const toggleDoc = (id: string) => setChecked((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <div className="p-3" data-screen="03-10">
      <div className="mb-2 flex flex-wrap items-center gap-1">
        <h1 className="mr-auto text-[15px] font-semibold">개인문서함</h1>
        <button className="btn" disabled={folders.length >= FOLDER_MAX} onClick={startNew}>신규</button>
        <button className="btn btn-primary" disabled={busy || sel === null || !name.trim()} onClick={() => void save()}>저장</button>
        <button className="btn btn-danger" disabled={typeof sel !== "number"} onClick={() => void remove()}>삭제</button>
        <span className="btn-sep" />
        <button className="btn" disabled={typeof sel !== "number"} onClick={() => setAdding(true)}>문서 담기</button>
        <button className="btn" disabled={typeof sel !== "number" || checked.size === 0} onClick={() => void takeOut()}>빼기</button>
      </div>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      <div className="flex flex-col gap-3 md:flex-row">
        <section className="md:w-[300px] md:shrink-0" aria-label="묶음">
          <div className="border border-line bg-panel">
            <div className="grid grid-cols-[28px_1fr_44px_60px] gap-1 border-b border-line bg-head px-2 py-1 font-semibold"><span>순서</span><span>묶음 이름</span><span className="text-right">문서</span><span>표시</span></div>
            {folders.length === 0 && <div className="px-2 py-4 text-center text-ink-2">묶음이 없습니다.</div>}
            {folders.map((f) => (
              <button key={f.folder_seq} className={`grid w-full grid-cols-[28px_1fr_44px_60px] gap-1 border-b border-line-soft px-2 py-1 text-left hover:bg-head ${sel === f.folder_seq ? "bg-accent-soft font-semibold" : ""}`} onClick={() => pick(f)}>
                <span className="text-ink-2">{f.sort_order}</span><span className="truncate">{f.name}</span><span className="text-right">{f.doc_count}</span>
                <span className="text-[11px] text-ink-2">{[f.show_progress_yn ? "진행" : "", f.show_done_yn ? "완료" : ""].filter(Boolean).join("·")}</span>
              </button>
            ))}
          </div>
          <p className="mt-1 text-[12px] text-ink-2">묶음은 최대 {FOLDER_MAX}개이고 본인만 봅니다.</p>
        </section>

        <section className="min-w-0 flex-1" aria-label="고른 묶음">
          {sel === null ? <div className="border border-line bg-panel px-3 py-6 text-center text-ink-2">왼쪽에서 묶음을 고르거나 [신규]를 누르세요.</div> : (
            <>
              <div className="mb-3 space-y-2 border border-line bg-panel p-3">
                <label className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-3"><span className="lbl req sm:w-[150px]">묶음 이름</span><input className="inp" maxLength={NAME_MAX} value={name} onChange={(e) => setName(e.target.value)} /></label>
                <div className="flex flex-col gap-1 sm:flex-row sm:gap-3"><span className="lbl sm:w-[150px]">결재함에 보임</span>
                  <span className="flex flex-wrap gap-4">
                    <label className="flex items-center gap-1"><input type="checkbox" checked={showProgress} onChange={(e) => setShowProgress(e.target.checked)} />진행 &gt; 상신 아래 보임</label>
                    <label className="flex items-center gap-1"><input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} />완료 &gt; 상신 아래 보임</label>
                  </span>
                </div>
                <div className="flex flex-col gap-1 sm:flex-row sm:gap-3"><span className="lbl sm:w-[150px]">양식으로 자동 담기</span>
                  <span className="flex flex-wrap gap-x-4 gap-y-1">{forms.map((f) => <label key={f.form_seq} className="flex items-center gap-1"><input type="checkbox" checked={autoForms.includes(f.form_seq)} onChange={() => toggleForm(f.form_seq)} />{f.form_name}</label>)}</span>
                </div>
                <label className="flex items-center gap-3"><span className="lbl sm:w-[150px]">순서</span><input className="inp num w-[80px]" inputMode="numeric" value={order} onChange={(e) => { if (/^\d*$/.test(e.target.value)) setOrder(e.target.value); }} /></label>
              </div>
              <h2 className="mb-1 font-semibold">담긴 문서 {typeof sel === "number" ? `(${docs.length})` : ""}</h2>
              <div className="overflow-x-auto border border-line bg-panel">
                <table className="w-full border-collapse text-left">
                  <thead><tr className="bg-head"><th className="w-8 border-b border-line px-2 py-1"><span className="sr-only">선택</span></th>{["배지", "제목", "양식", "문서번호", "상태", "담기구분", "담은 일시"].map((h) => <th key={h} scope="col" className="whitespace-nowrap border-b border-line px-2 py-1 font-semibold">{h}</th>)}</tr></thead>
                  <tbody>
                    {docs.length === 0 && <tr><td colSpan={8} className="px-2 py-5 text-center text-ink-2">담긴 문서가 없습니다.</td></tr>}
                    {docs.map((d) => (
                      <tr key={d.doc_id} className="border-b border-line-soft">
                        <td className="px-2"><input type="checkbox" aria-label={`${d.title} 선택`} checked={checked.has(d.doc_id)} onChange={() => toggleDoc(d.doc_id)} /></td>
                        <td className="whitespace-nowrap px-2 py-1"><StatusBadge status={d.badge ?? d.status} /></td>
                        <td className="px-2 py-1"><Link className="text-accent hover:underline" to={`/approval/docs/${encodeURIComponent(d.doc_id)}?from=folder`}>{d.title}</Link></td>
                        <td className="whitespace-nowrap px-2 py-1">{d.form_name}</td><td className="whitespace-nowrap px-2 py-1 text-ink-2">{d.doc_no ?? "미부여"}</td>
                        <td className="whitespace-nowrap px-2 py-1">{d.status}</td><td className="whitespace-nowrap px-2 py-1">{d.added_kind}</td><td className="whitespace-nowrap px-2 py-1 text-ink-2">{fmtDateTime(d.added_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      </div>
      {adding && typeof sel === "number" && <AddDialog folder={sel} onClose={() => setAdding(false)} onAdded={async (msg) => { notify(msg); await loadDocs(sel); await loadFolders(); reloadCounts(); }} />}
    </div>
  );
}

/** [문서 담기] 창: 내가 기안한 문서(임시저장 뺌)에서 고른다. */
function AddDialog({ folder, onClose, onAdded }: { folder: number; onClose: () => void; onAdded: (msg: string) => Promise<void> }) {
  const [box, setBox] = useState("진행상신");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<BoxPage | null>(null);
  const [picked, setPicked] = useState<Map<string, BoxRow>>(new Map());
  const [err, setErr] = useState("");
  useEffect(() => { get<BoxPage>(`ap/boxes/${encodeURIComponent(box)}${qs({ page, size: 15 })}`).then((r) => { setData(r); setErr(""); }).catch((e) => setErr(errMsg(e))); }, [box, page]);
  async function ok() {
    try {
      const r = await send<{ added: number; skipped: number }>("POST", `ap/folders/${folder}/docs`, { doc_ids: [...picked.keys()] });
      await onAdded(`${r.added}건 담았습니다.${r.skipped ? ` (${r.skipped}건은 이미 담겨 있습니다)` : ""}`);
      onClose();
    } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <Modal title="문서 담기" onClose={onClose} width={820} footer={<><button className="btn" onClick={onClose}>닫기</button><button className="btn btn-primary" disabled={picked.size === 0} onClick={() => void ok()}>담기</button></>}>
      <div className="mb-2 flex items-center gap-2">
        <span className="text-ink-2">내가 기안한 문서</span>
        <select className="inp w-auto" aria-label="함" value={box} onChange={(e) => { setBox(e.target.value); setPage(1); }}>
          <option value="진행상신">진행 &gt; 상신</option><option value="완료상신">완료 &gt; 상신</option><option value="회수">회수</option>
        </select>
      </div>
      {err && <div className="mb-1 text-danger" role="alert">{err}</div>}
      <DocRows rows={data?.items ?? []} empty="담을 수 있는 문서가 없습니다."
        select={{ checked: (r) => !!r.doc_id && picked.has(r.doc_id), toggle: (r) => { if (!r.doc_id) return; setPicked((m) => { const n = new Map(m); if (n.has(r.doc_id!)) n.delete(r.doc_id!); else n.set(r.doc_id!, r); return n; }); } }} />
      {data && <Pager page={data.page} pageSize={data.size} total={data.total} onPage={setPage} />}
    </Modal>
  );
}
