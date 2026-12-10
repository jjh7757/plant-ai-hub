// 02-02 직인관리 (02 5.2절): 공용 화면 틀 + 위쪽의 이미지 올리기 부품.
// 화면 틀에는 파일 칸이 없어 [이미지 바꾸기]가 올릴 주소만 알려 준다. 이미지는 올리기만 되고 내려받거나 볼 수 없다(7.10절).
import { post, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useState } from "react";
import { ImageUpload } from "../parts/ImageUpload";
import { ApprovalScreen } from "../shell/ApprovalScreen";
import { leavesOf } from "../api";
import { useGwData } from "../shell/GwData";
import { errMsg } from "../lib/format";

const MAX_BYTES = 2 * 1024 * 1024;

interface SealRow { seal_seq: number; seal_cd: string; seal_name: string }
interface Staged { attach_group_seq: number; image_serl: number; image_hash: string }

export default function SealAdmin() {
  const { notify } = useDialogs();
  const { menu } = useGwData();
  const prefix = leavesOf(menu).find((n) => n.program_id === "02-02")?.api_prefix;
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"replace" | "new">("replace");
  const [seals, setSeals] = useState<SealRow[]>([]);
  const [seal, setSeal] = useState("");
  const [err, setErr] = useState("");
  const [staged, setStaged] = useState<{ s: Staged; nonce: number } | null>(null);

  const loadSeals = useCallback(() => {
    if (!prefix) return;
    post<{ sheets: { seal?: { rows: SealRow[] } } }>(`${prefix}/query`, { cond: {} })
      .then((r) => { setSeals(r.sheets.seal?.rows ?? []); setErr(""); }).catch((e) => setErr(errMsg(e)));
  }, [prefix]);
  useEffect(() => { if (open && mode === "replace") loadSeals(); }, [open, mode, loadSeals]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 border-b border-line bg-panel px-2 py-1.5">
        <button className="btn" aria-expanded={open} onClick={() => setOpen((v) => !v)}>직인 이미지 올리기 {open ? "▴" : "▾"}</button>
        {staged && !open && <span className="ml-2 text-ink-2">새 직인 이미지를 올려 두었습니다. 아래 새 직인 화면에서 저장하십시오.</span>}
        {open && (
          <div className="mt-2 space-y-2">
            <div className="flex gap-1" role="group" aria-label="올릴 이미지의 종류">
              <button className={`btn ${mode === "replace" ? "btn-primary" : ""}`} aria-pressed={mode === "replace"} onClick={() => setMode("replace")}>있는 직인의 이미지 바꾸기</button>
              <button className={`btn ${mode === "new" ? "btn-primary" : ""}`} aria-pressed={mode === "new"} onClick={() => setMode("new")}>새 직인의 이미지 올려 두기</button>
            </div>
            <p className="text-[12px] text-ink-2">PNG(투명 배경), 2MB 이하. 올리기만 되고 다시 내려받거나 볼 수 없습니다. 이미지를 바꾸면 보안감사와 결재관리자에게 알립니다.</p>
            {err && <div className="text-danger" role="alert">{err}</div>}
            {mode === "replace" ? (
              <div className="space-y-2">
                <label className="block max-w-[360px]">
                  <span className="lbl req mb-1 block">직인</span>
                  <select className="inp" value={seal} onChange={(e) => setSeal(e.target.value)}>
                    <option value="">선택</option>
                    {seals.map((s) => <option key={s.seal_seq} value={s.seal_seq}>{s.seal_cd} · {s.seal_name}</option>)}
                  </select>
                </label>
                {seal && (
                  <ImageUpload<{ seal_seq: number; image_serl: number; image_hash: string }> key={seal} url={`fm/seals/${seal}/image`} maxBytes={MAX_BYTES} reason reasonRequired okLabel="이미지 바꾸기"
                    onDone={(r) => { notify(`이미지를 바꿨습니다. (해시 ${r.image_hash.slice(0, 12)})`); setSeal(""); }} />
                )}
              </div>
            ) : (
              <ImageUpload<Staged> url="fm/seals/image" maxBytes={MAX_BYTES} okLabel="올려 두기"
                onDone={(r) => { setStaged({ s: r, nonce: Date.now() }); setOpen(false); notify(`이미지를 올려 두었습니다. (해시 ${r.image_hash.slice(0, 12)}) 새 직인 정보를 채워 저장하십시오.`); }} />
            )}
          </div>
        )}
      </div>
      <div className="min-h-0 flex-1">
        <ApprovalScreen programId="02-02" nonce={staged?.nonce}
          init={staged ? { head: { attach_group_seq: staged.s.attach_group_seq, image_serl: staged.s.image_serl } } : undefined} />
      </div>
    </div>
  );
}
