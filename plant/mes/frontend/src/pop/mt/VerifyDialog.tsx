// [용해번호 대조] 창(5.10절, 03 7.14절). ERP 용해번호는 회색 글로만 보이고 입력 칸에 미리 채우지 않는다(화면의 값을 베끼는 대조를 막는다).
// 실물 각인·표시 값과 성적서의 용해번호를 사람이 직접 넣는다. 성적서 사본이 아직이면 종이 성적서 사진(단말 카메라)을 올려야 저장된다.
import { useRef, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { CertViewer } from "./CertViewer";
import { HeatKeys } from "./NumPad";
import { errMsg, fileToBase64, verifyTag, type TagRow, type VerifyResult } from "./mtApi";

type Field = "stamp" | "cert";

export function VerifyDialog({ tag, onClose, onDone }: { tag: TagRow; onClose: () => void; onDone: (r: VerifyResult) => void }) {
  const [stamp, setStamp] = useState("");
  const [cert, setCert] = useState("");
  const [active, setActive] = useState<Field>("stamp");
  const [note, setNote] = useState("");
  const [photo, setPhoto] = useState<{ name: string; data_b64: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  const set = (f: Field, v: string) => (f === "stamp" ? setStamp(v) : setCert(v));
  const cur = active === "stamp" ? stamp : cert;
  const needPhoto = !tag.cert_ready && !photo;
  const ready = stamp.trim() !== "" && cert.trim() !== "" && !needPhoto;

  const pick = async (file: File | undefined) => {
    if (!file) return;
    try { setPhoto({ name: file.name || "photo.jpg", data_b64: await fileToBase64(file) }); setErr(""); }
    catch (e) { setErr(errMsg(e, "사진을 읽지 못했습니다.")); }
  };

  const submit = async () => {
    setBusy(true); setErr("");
    try { onDone(await verifyTag(tag.tag_seq, { stamp_heat_no: stamp.trim(), cert_heat_no: cert.trim(), note: note.trim() || undefined, photo: photo ?? undefined })); }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  };

  const box = (f: Field, label: string, value: string) => (
    <button
      type="button"
      onClick={() => setActive(f)}
      aria-label={label}
      className={`flex h-16 w-full items-center justify-between rounded-lg border-2 px-4 text-3xl tracking-wider ${active === f ? "border-sky-600 bg-sky-50" : "border-slate-400 bg-white"}`}
    >
      <span className="text-base font-semibold tracking-normal text-slate-600">{label} ★</span><span>{value || <span className="text-slate-300">입력</span>}</span>
    </button>
  );

  return (
    <Modal
      title={`용해번호 대조 — ${tag.tag_no}`}
      wide
      footer={<>
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        <BigButton tone="primary" disabled={busy || !ready} onClick={() => void submit()}>대조 저장</BigButton>
      </>}
    >
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="flex flex-col gap-3">
          <div className="text-lg">
            <b>{tag.item_name}</b> · LotNo {tag.lot_no} · {tag.qty} {tag.unit_cd}
            <div className="mt-1 rounded bg-slate-100 px-3 py-2 text-slate-500">ERP 용해번호 <b className="tracking-wider">{tag.heat_no ?? "(없음)"}</b> <span className="text-base">(참고용: 아래 칸에 옮겨 적지 말고 실물과 성적서를 직접 보고 넣으세요)</span></div>
          </div>
          {box("stamp", "실물 각인·표시 값", stamp)}
          {box("cert", "성적서의 용해번호", cert)}
          <HeatKeys onKey={(c) => set(active, (cur + c).slice(0, 40))} onBack={() => set(active, cur.slice(0, -1))} onClear={() => set(active, "")} />
          <div className="flex items-center gap-3">
            <input ref={fileRef} type="file" accept="image/*" capture="environment" className="hidden" onChange={(e) => void pick(e.target.files?.[0])} />
            <BigButton onClick={() => fileRef.current?.click()}>{tag.cert_ready ? "사진 찍기(선택)" : "종이 성적서 사진 찍기"}</BigButton>
            <span className="text-base text-slate-600">{photo ? `찍은 사진: ${photo.name}` : tag.cert_ready ? "" : "성적서 사본이 없어 사진이 필요합니다"}</span>
          </div>
          <label className="block text-base text-slate-600">불일치 메모(선택)
            <input value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} className="mt-1 w-full rounded border border-slate-400 px-3 py-2 text-xl" />
          </label>
          {err && <div role="alert" className="text-red-700">{err}</div>}
        </div>
        <div>
          <div className="mb-1 text-base font-semibold text-slate-600">성적서 사본</div>
          {tag.issue_seq ? <CertViewer issueSeq={tag.issue_seq} compact /> : <div className="text-slate-500">성적서 정보가 없습니다.</div>}
        </div>
      </div>
    </Modal>
  );
}
