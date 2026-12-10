// 03-05 처리 의견 창. 상신·승인·전결·반려·보류·협조 확인·회수가 같은 창을 처리마다 다르게 채운다(03 5.5절).
// 기본 문구는 환경설정 `ap.*_comment_default`(3.2절) 값이다. 서버가 `comment_defaults`로 주면 그것을 쓰고,
// 아직 못 받았을 때만 아래 seed 값(`FALLBACK`)을 쓴다.
import { Modal } from "@plant/ui";
import { useState, type ReactNode } from "react";
import { errMsg } from "../lib/format";

export type OpinionKind = "상신" | "승인" | "전결" | "반려" | "보류" | "협조 확인" | "회수";

const COMMENT_MAX = 1000; // ap.comment_max_len

/** 서버 `comment_defaults`: 상신·승인·전결·협조 확인의 처음 문구 */
export interface CommentDefaults { submit: string; approve: string; final: string; coop: string }
const FALLBACK: CommentDefaults = { submit: "상신합니다. 재가 바랍니다.", approve: "해당 기안을 승인합니다.", final: "전결합니다.", coop: "검토하였습니다." };
const DEFAULT_KEY: Partial<Record<OpinionKind, keyof CommentDefaults>> = { 상신: "submit", 승인: "approve", 전결: "final", "협조 확인": "coop" };

interface Spec { title: string; initial: string; required: boolean; placeholder?: string; label: string }
const SPEC: Record<OpinionKind, Spec> = {
  상신: { title: "결재상신", initial: "", required: false, label: "의견" },
  승인: { title: "승인", initial: "", required: false, label: "의견" },
  전결: { title: "전결", initial: "", required: false, label: "의견" },
  반려: { title: "반려", initial: "", required: true, placeholder: "반려 사유를 입력하세요", label: "의견" },
  보류: { title: "보류", initial: "", required: true, placeholder: "보류 사유와 기안자에게 바라는 것을 입력하세요", label: "의견" },
  "협조 확인": { title: "협조", initial: "", required: false, label: "의견" },
  회수: { title: "회수", initial: "", required: true, placeholder: "회수 사유를 입력하세요", label: "사유" },
};

export function OpinionDialog({ kind, defaults, actingNotice, info, onSubmit, onClose }: {
  kind: OpinionKind;
  /** 서버가 준 기본 문구(`comment_defaults`). 없으면 seed 값 */
  defaults?: CommentDefaults;
  /** 대결로 처리할 때 창 머리의 안내(`acting_notice.text`) */
  actingNotice?: string | null;
  /** 처리마다 다른 안내(다음 칸, 전결생략 칸, 연동 안내, 결재선 요약 등) */
  info?: ReactNode;
  /** 던지면 창을 닫지 않고 문구를 보인다. `opinion`은 협조 확인에서만 값이 있다 */
  onSubmit: (comment: string, opinion?: "동의" | "반대 의견") => Promise<void>;
  onClose: () => void;
}) {
  const spec = SPEC[kind];
  const dk = DEFAULT_KEY[kind];
  const [text, setText] = useState(dk ? (defaults ?? FALLBACK)[dk] : spec.initial);
  const [opinion, setOpinion] = useState<"동의" | "반대 의견">("동의");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const need = spec.required || (kind === "협조 확인" && opinion === "반대 의견");
  const empty = text.trim() === "";

  async function ok() {
    setBusy(true); setErr("");
    try { await onSubmit(text.trim(), kind === "협조 확인" ? opinion : undefined); onClose(); } catch (e) { setErr(errMsg(e)); setBusy(false); }
  }
  return (
    <Modal title={spec.title} onClose={onClose} width={460}
      footer={<>
        <button className="btn" onClick={onClose}>취소</button>
        <button className={`btn ${kind === "반려" || kind === "회수" ? "btn-danger" : "btn-primary"}`} disabled={busy || (need && empty)} onClick={() => void ok()}>확인</button>
      </>}>
      {actingNotice && <div className="mb-2 border border-[#ecd9a0] bg-warn-soft px-2 py-1">{actingNotice}</div>}
      {info && <div className="mb-2 text-ink-2">{info}</div>}
      {kind === "협조 확인" && (
        <div className="mb-2 flex gap-4" role="radiogroup" aria-label="협조 의견">
          {(["동의", "반대 의견"] as const).map((o) => (
            <label key={o} className="flex items-center gap-1"><input type="radio" name="coop-opinion" checked={opinion === o} onChange={() => setOpinion(o)} />{o}</label>
          ))}
        </div>
      )}
      <label className="block">
        <span className={`lbl mb-1 block ${need ? "req" : ""}`}>{spec.label}</span>
        <textarea className="inp" rows={5} autoFocus maxLength={COMMENT_MAX} value={text} placeholder={spec.placeholder} onChange={(e) => setText(e.target.value)} />
        <span className="block text-right text-[12px] text-ink-2">{text.length}/{COMMENT_MAX}</span>
      </label>
      {err && <div className="mt-1 text-danger" role="alert">{err}</div>}
    </Modal>
  );
}
