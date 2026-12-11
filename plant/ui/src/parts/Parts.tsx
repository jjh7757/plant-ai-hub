// 공통 부품: 변경내역 팝업, 결재상태 팝업, 첨부파일관리 탭. 화면 정의의 change_log·appr·attach 항목이 있을 때만 그려지고,
// 주소와 응답 모양은 규격 2.5절 "공통 부품의 주소" 하나만 받는다.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, del, download, get, qs, upload } from "../api/client";
import type { Json } from "../api/types";
import { Modal, useDialogs } from "../shell/Dialogs";

function useFetched<T>(url: string | null, reloadKey = 0) {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!url) return;
    let live = true;
    setErr("");
    get<T>(url).then((d) => live && setData(d)).catch((e) => live && setErr(e instanceof ApiError ? e.message : "불러오지 못했습니다."));
    return () => { live = false; };
  }, [url, reloadKey]);
  return { data, err };
}

function SimpleTable({ cols, rows, height = 240 }: { cols: { name: string; label: string; w?: number }[]; rows: Json[]; height?: number }) {
  return (
    <div className="sheet-scroll" style={{ height }}>
      <table className="w-full border-collapse">
        <thead className="sticky top-0 bg-head">
          <tr>{cols.map((c) => <th key={c.name} className="h-[26px] border-b border-line px-2 text-left font-semibold" style={{ width: c.w }}>{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>{cols.map((c) => <td key={c.name} className="h-[26px] border-b border-line-soft px-2">{r[c.name] == null ? "" : String(r[c.name])}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 && <div className="p-4 text-center text-ink-2">내용이 없습니다.</div>}
    </div>
  );
}

/** `GET sy/change-log?program_id=&table=a,b&key=` → `{rows: [{changed_at, changed_by, action, table, row_key, field, before, after}]}` */
export function ChangeLogPopup({ programId, tables, keyValue, onClose }: { programId: string; tables: string[]; keyValue: unknown; onClose: () => void }) {
  const url = `sy/change-log${qs({ program_id: programId, table: tables.join(","), key: keyValue })}`;
  const { data, err } = useFetched<{ rows: Json[] }>(url);
  return (
    <Modal title="변경내역" onClose={onClose} width={860}>
      {err ? <div className="text-danger">{err}</div> : (
        <SimpleTable rows={data?.rows ?? []} cols={[
          { name: "changed_at", label: "작업일시", w: 150 }, { name: "changed_by", label: "작업자", w: 80 }, { name: "action", label: "처리구분", w: 70 },
          { name: "table", label: "테이블", w: 110 }, { name: "row_key", label: "행", w: 60 }, { name: "field", label: "항목", w: 100 },
          { name: "before", label: "변경 전" }, { name: "after", label: "변경 후" },
        ]} />
      )}
    </Modal>
  );
}

interface ApprStatus {
  head?: Json; steps: Json[]; doc_url?: string | null; rounds?: unknown[]; source?: string;
}

/** `GET sy/appr/{doc_kind_cd}/{키}/status?round=` */
export function ApprovalStatusPopup({ docKind, keyValue, onClose }: { docKind: string; keyValue: unknown; onClose: () => void }) {
  const [round, setRound] = useState<string>("");
  const { data, err } = useFetched<ApprStatus>(`sy/appr/${encodeURIComponent(docKind)}/${encodeURIComponent(String(keyValue))}/status${qs({ round })}`);
  const h = data?.head ?? {};
  return (
    <Modal title="결재상태" onClose={onClose} width={780}
      footer={<>
        {data?.rounds && data.rounds.length > 1 && (
          <select className="inp" style={{ width: 110 }} aria-label="상신 회차" value={round || String(h.round ?? "")} onChange={(e) => setRound(e.target.value)}>
            {data.rounds.map((r) => <option key={String(r)} value={String(r)}>{String(r)}회차</option>)}
          </select>
        )}
        {data?.doc_url && <a className="btn" href={data.doc_url} target="_blank" rel="noopener noreferrer" style={{ lineHeight: "22px" }}>결재문서보기</a>}
      </>}>
      {err ? <div className="text-danger">{err}</div> : (
        <>
          <div className="mb-2 grid grid-cols-4 gap-x-3 gap-y-1">
            {[["문서 종류", "doc_type"], ["문서번호", "doc_no"], ["상신 회차", "round"], ["결재문서번호", "appr_doc_no"], ["결재상태", "status"]].map(([l, k]) => (
              <div key={k} className="flex gap-1.5"><span className="lbl">{l}</span><span>{h[k] == null ? "" : String(h[k])}</span></div>
            ))}
          </div>
          <SimpleTable rows={data?.steps ?? []} cols={[
            { name: "step", label: "단계", w: 50 }, { name: "kind", label: "구분", w: 60 }, { name: "handler", label: "처리자", w: 150 },
            { name: "dept", label: "부서", w: 100 }, { name: "status", label: "상태", w: 70 }, { name: "handled_at", label: "처리일시", w: 140 }, { name: "comment", label: "의견" },
          ]} />
          {data?.source && <div className="mt-1 text-[12px] text-ink-2">자료: {data.source}</div>}
        </>
      )}
    </Modal>
  );
}

const GRADES = [{ v: 1, l: "공개" }, { v: 2, l: "사내" }, { v: 3, l: "대외비" }, { v: 4, l: "통제기술" }];
const ORIGINS = [{ v: 1, l: "자사" }, { v: 2, l: "발주처 제공" }, { v: 3, l: "라이선서 제공" }];

/** 첨부파일관리 탭. 목록 `GET sy/attach/{묶음}`, 올리기 `POST sy/attach`(multipart), 내려받기와 삭제는 `…/{묶음}/{serl}` */
export function AttachTab({ programId, groupSeq, canWrite, onNewGroup, rowKey }: {
  programId: string; groupSeq: unknown; canWrite: boolean; onNewGroup: (groupSeq: number) => void;
  /** 행 첨부: 문서(행)의 키. 주면 모든 호출에 `row_key`를 싣고, 새 묶음은 서버가 그 행에 바로 건다(저장이 필요 없다) */
  rowKey?: unknown;
}) {
  const { notify, confirm } = useDialogs();
  const [reload, setReload] = useState(0);
  const [sel, setSel] = useState<number | null>(null);
  const [grade, setGrade] = useState(2);
  const [origin, setOrigin] = useState(1);
  const fileRef = useRef<HTMLInputElement>(null);
  const has = groupSeq !== undefined && groupSeq !== null && groupSeq !== "";
  const q = rowKey !== undefined ? { program_id: programId, row_key: String(rowKey) } : { program_id: programId };
  const { data, err } = useFetched<{ rows: Json[] }>(has ? `sy/attach/${groupSeq}${qs(q)}` : null, reload);
  const rows = has ? data?.rows ?? [] : [];
  const fail = useCallback((e: unknown) => notify(e instanceof ApiError ? e.message : "처리하지 못했습니다.", "error"), [notify]);

  async function onFile(file: File | undefined) {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (has) form.append("group_seq", String(groupSeq));
    if (rowKey !== undefined) form.append("row_key", String(rowKey));
    form.append("sec_grade", String(grade));
    form.append("data_origin", String(origin));
    try {
      const r = await upload<{ group_seq: number; serl: number }>(`sy/attach${qs({ program_id: programId })}`, form);
      if (!has) { onNewGroup(r.group_seq); notify(rowKey !== undefined ? "파일을 올렸습니다." : "새 첨부 묶음을 만들었습니다. 저장해야 문서에 붙습니다."); }
      else notify("파일을 올렸습니다.");
      setReload((n) => n + 1);
    } catch (e) { fail(e); }
    if (fileRef.current) fileRef.current.value = "";
  }
  const chosen = rows.find((r) => r.serl === sel);
  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <input ref={fileRef} type="file" hidden onChange={(e) => void onFile(e.target.files?.[0])} />
        {canWrite && <>
          <span className="lbl">등급</span>
          <select className="inp" style={{ width: 90 }} aria-label="파일 등급" value={grade} onChange={(e) => setGrade(Number(e.target.value))}>{GRADES.map((g) => <option key={g.v} value={g.v}>{g.l}</option>)}</select>
          <span className="lbl">출처</span>
          <select className="inp" style={{ width: 110 }} aria-label="자료 출처" value={origin} onChange={(e) => setOrigin(Number(e.target.value))}>{ORIGINS.map((g) => <option key={g.v} value={g.v}>{g.l}</option>)}</select>
          <button className="btn" onClick={() => fileRef.current?.click()}>파일추가</button>
        </>}
        <button className="btn" disabled={!chosen} onClick={() => chosen && download(`sy/attach/${groupSeq}/${chosen.serl}${qs(q)}`, String(chosen.name)).catch(fail)}>내려받기</button>
        {canWrite && <button className="btn btn-danger" disabled={!chosen} onClick={async () => {
          if (!chosen || !(await confirm(`"${chosen.name}"을(를) 삭제할까요?`, { ok: "삭제", danger: true }))) return;
          try { await del(`sy/attach/${groupSeq}/${chosen.serl}${qs(q)}`); setSel(null); setReload((n) => n + 1); } catch (e) { fail(e); }
        }}>삭제</button>}
      </div>
      {err ? <div className="text-danger">{err}</div> : (
        <div className="sheet-scroll min-h-[120px] flex-1">
          <table className="w-full border-collapse">
            <thead className="sticky top-0 bg-head"><tr>{["파일명", "크기", "등급", "출처", "올린 사람", "올린 일시"].map((l) => <th key={l} className="h-[26px] border-b border-line px-2 text-left font-semibold">{l}</th>)}</tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={String(r.serl)} className={sel === r.serl ? "bg-accent-soft" : ""} onClick={() => setSel(r.serl as number)}>
                  {["name", "size", "grade", "origin", "uploader", "uploaded_at"].map((k) => <td key={k} className="h-[26px] border-b border-line-soft px-2">{r[k] == null ? "" : String(r[k])}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <div className="p-4 text-center text-ink-2">첨부된 파일이 없습니다.</div>}
        </div>
      )}
    </div>
  );
}
