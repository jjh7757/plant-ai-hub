// 작업반 알림 띠의 목록 (01 7.12절 "작업반 알림", 9.4절 GET /notices, POST /notices/{알림}/ack).
// [확인]하면 작업반 전체에서 읽음이 된다. 닫을 때 머리 띠의 안 읽은 수를 다시 읽는다.
import { useEffect, useState } from "react";
import { BigButton } from "./BigButton";
import { Modal } from "./Modal";
import { PopApiError, popGet, popPost, type PopNotice } from "./api";

export function NoticeList({ onClose }: { onClose: () => void }) {
  const [rows, setRows] = useState<PopNotice[] | null>(null);
  const [err, setErr] = useState("");

  const load = async () => {
    try { setRows((await popGet<{ notices: PopNotice[] }>("/notices")).notices); }
    catch (e) { setErr(e instanceof PopApiError ? e.message : "알림을 받지 못했습니다."); }
  };
  useEffect(() => { void load(); }, []);

  const ack = async (id: number) => {
    try { await popPost(`/notices/${id}/ack`); await load(); }
    catch (e) { setErr(e instanceof PopApiError ? e.message : "확인하지 못했습니다."); }
  };

  return (
    <Modal title="작업반 알림" wide onClose={onClose}>
      {err && <div role="alert" className="text-red-700">{err}</div>}
      {rows === null && !err && <div>불러오는 중입니다.</div>}
      {rows && rows.length === 0 && <div>알림이 없습니다.</div>}
      <ul className="flex flex-col gap-2">
        {(rows ?? []).map((n) => (
          <li key={n.item_seq} className={`flex items-center gap-3 rounded border p-3 ${n.read_at ? "border-slate-200 text-slate-500" : "border-amber-400 bg-amber-50"}`}>
            <span className="rounded bg-slate-200 px-2 text-base">{n.importance ?? ""}</span>
            <span className="flex-1">{n.text}</span>
            {n.read_at
              ? <span className="text-base">확인 {n.read_by_name ?? ""}</span>
              : <BigButton tone="primary" onClick={() => void ack(n.item_seq)}>확인</BigButton>}
          </li>
        ))}
      </ul>
    </Modal>
  );
}
