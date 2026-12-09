// 03-04 도구 `개인문서함에 담기`(기안자): 내 묶음을 골라 이 문서를 담는다(03 5.4·5.10절).
import { get, Modal } from "@plant/ui";
import { useEffect, useState } from "react";
import { errMsg } from "../lib/format";
import { send } from "./http";

interface Folder { folder_seq: number; name: string; doc_count: number }

export function FolderPickDialog({ docId, onDone, onClose }: { docId: string; onDone: (msg: string) => void; onClose: () => void }) {
  const [folders, setFolders] = useState<Folder[] | null>(null);
  const [pick, setPick] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { get<{ folders: Folder[] }>("ap/folders").then((r) => setFolders(r.folders)).catch((e) => setErr(errMsg(e))); }, []);
  async function ok() {
    if (pick === null) return;
    setBusy(true); setErr("");
    try {
      const r = await send<{ added: number; skipped: number }>("POST", `ap/folders/${pick}/docs`, { doc_ids: [docId] });
      onDone(r.added ? "개인문서함에 담았습니다." : "이미 담겨 있습니다.");
      onClose();
    } catch (e) { setErr(errMsg(e)); setBusy(false); }
  }
  return (
    <Modal title="개인문서함에 담기" onClose={onClose} width={380}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" disabled={busy || pick === null} onClick={() => void ok()}>담기</button></>}>
      {folders && folders.length === 0 && <div className="text-ink-2">묶음이 없습니다. 환경설정 &gt; 개인문서함에서 먼저 만드세요.</div>}
      <ul role="radiogroup" aria-label="묶음">
        {(folders ?? []).map((f) => (
          <li key={f.folder_seq}><label className="flex items-center gap-2 py-1"><input type="radio" name="folder" checked={pick === f.folder_seq} onChange={() => setPick(f.folder_seq)} />{f.name}<span className="text-ink-2">({f.doc_count})</span></label></li>
        ))}
      </ul>
      {err && <div className="mt-2 text-danger" role="alert">{err}</div>}
    </Modal>
  );
}
