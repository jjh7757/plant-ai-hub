// 03-08 인쇄: 옵션을 고르고 서버가 만든 PDF를 미리 본 뒤 브라우저 인쇄 창으로 넘긴다(03 5.8절, 7.8절).
// PDF는 내려받기 주소를 주지 않는다. 응답을 Blob으로 받아 이 창의 iframe에만 보이고, 창을 닫으면 버린다.
// 미리보기와 인쇄를 누를 때마다 서버에 인쇄 기록이 한 줄 남는다.
import { Modal } from "@plant/ui";
import { useEffect, useRef, useState } from "react";
import { errMsg } from "../lib/format";
import { sendBlob } from "./http";
import type { DocOpen } from "./types";

interface Opts { opinions: boolean; comments: boolean; attachments: boolean; seal: boolean }

export function PrintDialog({ doc, onClose }: { doc: DocOpen; onClose: () => void }) {
  const [opts, setOpts] = useState<Opts>({ opinions: true, comments: false, attachments: false, seal: false });
  const [reason, setReason] = useState("");
  const [url, setUrl] = useState<string | null>(null);
  const [shown, setShown] = useState<string>(""); // 미리보기에 쓴 옵션. 바뀌면 인쇄를 막는다
  const [meta, setMeta] = useState<{ pages?: string; wm?: boolean; seal?: string } | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const frame = useRef<HTMLIFrameElement>(null);
  const key = JSON.stringify({ opts, reason: opts.seal ? reason : "" });
  const allowed = doc.print.allowed;

  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);

  async function preview() {
    setBusy(true); setErr("");
    try {
      const { blob, headers } = await sendBlob("POST", `ap/docs/${encodeURIComponent(doc.doc_id)}/print`, { ...opts, seal_reason: opts.seal ? reason.trim() : undefined });
      setUrl(URL.createObjectURL(new Blob([blob], { type: "application/pdf" })));
      setShown(key);
      setMeta({ pages: headers.get("X-Print-Pages") ?? undefined, wm: headers.get("X-Print-Watermark") === "1", seal: headers.get("X-Print-Seal-No") ?? undefined });
    } catch (e) { setErr(errMsg(e)); setUrl(null); setMeta(null); } finally { setBusy(false); }
  }
  const ready = !!url && shown === key;
  function doPrint() {
    const w = frame.current?.contentWindow;
    if (!w) return;
    w.focus();
    w.print();
  }
  const set = (k: keyof Opts) => (e: React.ChangeEvent<HTMLInputElement>) => setOpts((o) => ({ ...o, [k]: e.target.checked }));
  const sealNeedsReason = opts.seal && !reason.trim();

  return (
    <Modal title="인쇄" onClose={onClose} width={760}
      footer={<>
        <button className="btn" onClick={onClose}>취소</button>
        {allowed && <button className="btn btn-primary" disabled={!ready} onClick={doPrint}>인쇄</button>}
      </>}>
      {!allowed ? (
        <div role="alert" className="text-danger">{doc.print.blocked_message ?? "인쇄할 수 없는 문서입니다."}</div>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <label className="flex items-center gap-1"><input type="checkbox" checked={opts.opinions} onChange={set("opinions")} />결재의견 포함</label>
            <label className="flex items-center gap-1"><input type="checkbox" checked={opts.comments} onChange={set("comments")} />결재 댓글 포함</label>
            <label className="flex items-center gap-1"><input type="checkbox" checked={opts.attachments} onChange={set("attachments")} />첨부 목록 포함</label>
            {doc.print.seal_available && <label className="flex items-center gap-1"><input type="checkbox" checked={opts.seal} onChange={set("seal")} />직인 넣기</label>}
          </div>
          {opts.seal && (
            <label className="flex items-center gap-2"><span className="lbl req w-[100px]">직인 사용 사유</span>
              <input className="inp" maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
            </label>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn" disabled={busy || sealNeedsReason} onClick={() => void preview()}>{url ? "미리보기 다시 만들기" : "미리보기"}</button>
            {meta && <span className="text-[12px] text-ink-2">{meta.pages ? `${meta.pages}쪽` : ""}{meta.wm ? " · 워터마크 있음" : ""}{meta.seal ? ` · 직인사용번호 ${meta.seal}` : ""}</span>}
            {url && !ready && <span className="text-[12px] text-[#8a5a00]">옵션이 바뀌었습니다. 미리보기를 다시 만드세요.</span>}
          </div>
          <p className="text-[12px] text-ink-2">미리보기와 인쇄를 누를 때마다 인쇄 기록이 한 줄 남습니다. 인쇄물은 서버가 만든 PDF이며 내려받을 수 없습니다.</p>
          {err && <div className="text-danger" role="alert">{err}</div>}
          <div className="h-[52vh] border border-line bg-ro">
            {url ? <iframe ref={frame} src={url} title="인쇄 미리보기" className="h-full w-full border-0" /> : <div className="flex h-full items-center justify-center text-ink-2">{busy ? "만드는 중입니다." : "[미리보기]를 누르면 인쇄물이 보입니다."}</div>}
          </div>
        </div>
      )}
    </Modal>
  );
}
