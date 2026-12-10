// 이미지 파일 하나를 multipart로 올리는 부품(직인 이미지 등). 올리기만 한다. 올린 이미지를 보이거나 내려받는 길은 없다.
import { api } from "@plant/ui";
import { useRef, useState } from "react";
import { errMsg } from "../lib/format";

export function ImageUpload<R>({ url, accept = "image/png", maxBytes, reason, reasonRequired, okLabel = "올리기", onDone }: {
  /** `/api/v1/gw/…` 아래 주소(`fm/seals/image` 꼴) */
  url: string;
  accept?: string;
  maxBytes?: number;
  /** 사유 칸을 보일지(직인 이미지 바꾸기) */
  reason?: boolean;
  reasonRequired?: boolean;
  okLabel?: string;
  onDone: (result: R) => void;
}) {
  const file = useRef<HTMLInputElement>(null);
  const [picked, setPicked] = useState<File | null>(null);
  const [why, setWhy] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  function pick(f: File | null) {
    setErr("");
    if (f && maxBytes && f.size > maxBytes) { setErr(`파일이 너무 큽니다. ${(maxBytes / 1024 / 1024).toFixed(0)}MB 이하여야 합니다.`); setPicked(null); return; }
    setPicked(f);
  }
  async function send() {
    if (!picked) return;
    setBusy(true); setErr("");
    const form = new FormData();
    form.append("file", picked);
    if (reason) form.append("reason", why.trim());
    try {
      const r = await api<R>("POST", url, form);
      setPicked(null); setWhy("");
      if (file.current) file.current.value = "";
      onDone(r);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }
  return (
    <div className="flex flex-wrap items-end gap-2">
      <label className="block">
        <span className="lbl mb-1 block">파일</span>
        <input ref={file} type="file" accept={accept} className="max-w-[220px] text-[12px]" onChange={(e) => pick(e.target.files?.[0] ?? null)} />
      </label>
      {reason && (
        <label className="block min-w-[180px] flex-1">
          <span className={`lbl mb-1 block ${reasonRequired ? "req" : ""}`}>사유</span>
          <input className="inp" maxLength={200} value={why} onChange={(e) => setWhy(e.target.value)} />
        </label>
      )}
      <button className="btn btn-primary" disabled={busy || !picked || (!!reasonRequired && !why.trim())} onClick={() => void send()}>{okLabel}</button>
      {err && <span className="basis-full text-danger" role="alert">{err}</span>}
    </div>
  );
}
