// 03-04 `결재 댓글`: 목록(이름 직급, 일시, 내용, 첨부, 본인 댓글 [삭제]) + 입력 칸(1000자, ☐첨부) + [등록](03 5.4절).
import { useDialogs } from "@plant/ui";
import { useRef, useState } from "react";
import { errMsg, fmtDateTime } from "../lib/format";
import { AttachList } from "./AttachList";
import { send } from "./http";
import type { DocComment } from "./types";

const MAX = 1000; // ap.comment_max_len

export function Comments({ docId, comments, onChanged }: { docId: string; comments: DocComment[]; onChanged: () => Promise<void> | void }) {
  const { notify, confirm } = useDialogs();
  const [text, setText] = useState("");
  const [withFile, setWithFile] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const base = `ap/docs/${encodeURIComponent(docId)}/comments`;

  async function add() {
    setBusy(true); setErr("");
    try {
      if (withFile && files.length) {
        const form = new FormData();
        form.append("body", text.trim());
        files.forEach((f) => form.append("files", f));
        await send("POST", base, undefined, { form });
      } else {
        await send("POST", base, { body: text.trim() });
      }
      setText(""); setFiles([]); setWithFile(false);
      if (fileInput.current) fileInput.current.value = "";
      await onChanged();
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }
  async function remove(c: DocComment) {
    if (!(await confirm("이 댓글을 지웁니다.", { ok: "지우기", danger: true }))) return;
    try { await send("DELETE", `${base}/${c.cmt_seq}`); await onChanged(); } catch (e) { notify(errMsg(e), "error"); }
  }

  return (
    <div>
      {comments.length === 0 && <div className="mb-2 text-ink-2">댓글이 없습니다.</div>}
      <ul className="mb-2">
        {comments.map((c) => (
          <li key={c.cmt_seq} className="border-b border-line-soft py-2">
            <div className="flex flex-wrap items-center gap-2">
              <b>{c.writer_label}</b><span className="text-[12px] text-ink-2">{fmtDateTime(c.written_at)}</span>
              {c.mine && <button className="btn ml-auto" onClick={() => void remove(c)}>삭제</button>}
            </div>
            {c.deleted_yn
              ? <div className="text-ink-2">{c.deleted_text ?? "삭제된 댓글입니다."}</div>
              : <div className="whitespace-pre-wrap break-words">{c.body}</div>}
            {c.attachments.length > 0 && <div className="mt-1"><AttachList docId={docId} items={c.attachments} group={c.attachments[0]?.attach_group_seq} /></div>}
          </li>
        ))}
      </ul>
      <label className="block">
        <span className="sr-only">댓글 입력</span>
        <textarea className="inp" rows={3} maxLength={MAX} value={text} placeholder="댓글을 입력하세요" onChange={(e) => setText(e.target.value)} />
      </label>
      <div className="mt-1 flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-1"><input type="checkbox" checked={withFile} onChange={(e) => setWithFile(e.target.checked)} />첨부</label>
        {withFile && <input ref={fileInput} type="file" multiple className="max-w-[240px] text-[12px]" onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />}
        <span className="ml-auto text-[12px] text-ink-2">{text.length}/{MAX}</span>
        <button className="btn btn-primary" disabled={busy || !text.trim()} onClick={() => void add()}>등록</button>
      </div>
      {err && <div className="mt-1 text-danger" role="alert">{err}</div>}
    </div>
  );
}
