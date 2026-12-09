// 03-09 참조문서 고르기: 내가 볼 수 있는 문서에서 고른다(03 5.9절). 임시저장은 참조할 수 없고, 최대 10건이다.
// 새 문서에 참조로 이어도 새 문서를 보는 사람에게 참조된 문서의 열람 권한이 생기지 않는다(서버 규칙).
import { get, Modal } from "@plant/ui";
import { useEffect, useState } from "react";
import { errMsg, qs } from "../lib/format";
import { Pager } from "../parts/Pager";
import { DocRows } from "./DocRows";
import type { BoxPage, BoxRow } from "./types";

export const REF_MAX = 10;
const BOXES: [string, string][] = [["완료상신", "완료 > 상신"], ["완료승인", "완료 > 승인"], ["완료수신", "완료 > 수신"], ["완료반려", "완료 > 반려"], ["완료참조열람", "완료 > 참조/열람"],
  ["결재할문서", "결재할 문서"], ["회수", "회수"], ["진행상신", "진행 > 상신"], ["진행승인", "진행 > 승인"], ["진행참조열람", "진행 > 참조/열람"]];
const PERIODS = ["전체기간", "1주", "1개월", "3개월"];

export function RefPicker({ chosen, onPick, onClose }: { chosen: number[]; onPick: (rows: BoxRow[]) => void; onClose: () => void }) {
  const [box, setBox] = useState("완료상신");
  const [form, setForm] = useState("");
  const [forms, setForms] = useState<{ form_seq: number; form_name: string }[]>([]);
  const [period, setPeriod] = useState("전체기간");
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<BoxPage | null>(null);
  const [picked, setPicked] = useState<Map<number, BoxRow>>(new Map());
  const [err, setErr] = useState("");

  useEffect(() => { get<{ forms: { form_seq: number; form_name: string }[] }>("ap/forms").then((r) => setForms(r.forms)).catch(() => {}); }, []);
  useEffect(() => {
    get<BoxPage>(`ap/ref-candidates${qs({ box, q, form, period, page, size: 10 })}`).then((r) => { setData(r); setErr(""); }).catch((e) => { setData(null); setErr(errMsg(e)); });
  }, [box, q, form, period, page]);

  const room = REF_MAX - chosen.length;
  const toggle = (r: BoxRow) => setPicked((m) => { const n = new Map(m); if (n.has(r.doc_seq)) n.delete(r.doc_seq); else if (n.size < room) n.set(r.doc_seq, r); return n; });
  const search = () => { const t = text.trim(); if (t && t.length < 2) { setErr("검색어는 두 글자 이상 입력하십시오."); return; } setQ(t); setPage(1); };

  return (
    <Modal title="참조문서 고르기" onClose={onClose} width={860}
      footer={<><span className="mr-auto self-center text-[12px] text-ink-2">{chosen.length + picked.size}/{REF_MAX}건</span>
        <button className="btn" onClick={onClose}>닫기</button>
        <button className="btn btn-primary" disabled={picked.size === 0} onClick={() => { onPick([...picked.values()]); onClose(); }}>담기</button></>}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <select className="inp w-auto" aria-label="함" value={box} onChange={(e) => { setBox(e.target.value); setPage(1); }}>{BOXES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select>
        <select className="inp w-auto" aria-label="양식" value={form} onChange={(e) => { setForm(e.target.value); setPage(1); }}><option value="">모든 양식</option>{forms.map((f) => <option key={f.form_seq} value={f.form_seq}>{f.form_name}</option>)}</select>
        <select className="inp w-auto" aria-label="기간" value={period} onChange={(e) => { setPeriod(e.target.value); setPage(1); }}>{PERIODS.map((p) => <option key={p}>{p}</option>)}</select>
        <form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); search(); }}>
          <input className="inp w-[190px]" placeholder="제목·문서번호·결재 문서 ID" aria-label="검색" value={text} onChange={(e) => setText(e.target.value)} /><button className="btn" type="submit">검색</button>
        </form>
      </div>
      {err && <div className="mb-1 text-danger" role="alert">{err}</div>}
      <DocRows rows={data?.items ?? []} empty="참조할 수 있는 문서가 없습니다."
        select={{ checked: (r) => chosen.includes(r.doc_seq) || picked.has(r.doc_seq), disabled: (r) => chosen.includes(r.doc_seq) || (!picked.has(r.doc_seq) && picked.size >= room), toggle }} />
      {data && <Pager page={data.page} pageSize={data.size} total={data.total} onPage={setPage} />}
    </Modal>
  );
}
