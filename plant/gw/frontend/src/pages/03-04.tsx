// 03-04 문서 보기 — 머리 → 도구 → 결재선 → 결재의견 → 상신내용 → 첨부 → 결재 댓글(03 5.4절). 처리 버튼은 서버가 준 `buttons`대로.
import { get, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { AttachList } from "../approval/AttachList";
import { BodyView } from "../approval/BodyView";
import { Comments } from "../approval/Comments";
import { GradeBadge } from "../approval/DocRows";
import { DocMapDialog } from "../approval/DocMapDialog";
import { FolderPickDialog } from "../approval/FolderPickDialog";
import { isConflict, send } from "../approval/http";
import { LinesView } from "../approval/LinesView";
import { OpinionDialog, type OpinionKind } from "../approval/OpinionDialog";
import { PrintDialog } from "../approval/PrintDialog";
import type { ActResult, DocComment, DocOpen } from "../approval/types";
import { ViewLogDialog } from "../approval/ViewLogDialog";
import { errMsg, fmtDateTime } from "../lib/format";
import { Badge } from "../parts/Badge";
import { StatusBadge } from "../parts/StatusBadge";
import { useGwData } from "../shell/GwData";

const ACTION_BUTTONS: OpinionKind[] = ["승인", "전결", "반려", "보류", "협조 확인", "회수"];
const DONE_TEXT: Record<string, string> = { 승인: "승인되었습니다.", 전결: "승인되었습니다.", 반려: "반려되었습니다.", 보류: "보류되었습니다. 기안자에게 알렸습니다.", "협조 확인": "협조 확인되었습니다.", 회수: "회수되었습니다." };

const Section = ({ title, children, id }: { title: string; children: React.ReactNode; id: string }) => (
  <section className="mb-4" aria-labelledby={id}>
    <h2 id={id} className="mb-1 border-b-2 border-accent pb-1 text-[14px] font-semibold">{title}</h2>
    {children}
  </section>
);

/** 대외비 이상 문서의 화면 워터마크(7.8절): "{사번} {이름} {열람 일시}"를 비스듬히 겹친다. 갈무리를 막지는 못한다. */
function Watermark({ text }: { text: string }) {
  const rows = Array.from({ length: 12 }, (_, i) => i);
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 z-10 select-none overflow-hidden">
      <div className="absolute -inset-1/2 flex rotate-[-24deg] flex-col justify-around opacity-[0.12]">
        {rows.map((r) => <div key={r} className="whitespace-nowrap text-[18px] font-bold tracking-wide">{Array(8).fill(text).join("          ")}</div>)}
      </div>
    </div>
  );
}

export default function DocView() {
  const { docId = "" } = useParams();
  const [sp] = useSearchParams();
  const from = sp.get("from");
  const navigate = useNavigate();
  const location = useLocation();
  const { notify } = useDialogs();
  const { reloadCounts } = useGwData();
  const [doc, setDoc] = useState<DocOpen | null>(null);
  const [err, setErr] = useState("");
  const [dlg, setDlg] = useState<null | { t: "act"; kind: OpinionKind } | { t: "print" } | { t: "log" } | { t: "map" } | { t: "folder" }>(null);
  const [menu, setMenu] = useState(false);
  const fetched = useRef("");

  const load = useCallback(async () => {
    try {
      const d = await get<DocOpen>(`ap/docs/${encodeURIComponent(docId)}${from ? `?from=${encodeURIComponent(from)}` : ""}`);
      setDoc(d); setErr("");
    } catch (e) { setDoc(null); setErr(errMsg(e)); }
  }, [docId, from]);

  useEffect(() => {
    // 열 때마다 열람 이력이 남으므로 같은 문서를 두 번 읽지 않는다(StrictMode의 이중 실행 포함).
    if (fetched.current === docId) return;
    fetched.current = docId;
    setDoc(null);
    void load();
  }, [docId, load]);

  const reloadComments = useCallback(async () => {
    const r = await get<{ comments: DocComment[] }>(`ap/docs/${encodeURIComponent(docId)}/comments`);
    setDoc((d) => (d ? { ...d, comments: r.comments } : d));
  }, [docId]);

  const goList = () => (location.key !== "default" ? navigate(-1) : navigate("/approval/"));

  // 처리 창에 보일 안내: 다음 칸, 전결로 생략될 칸, 연동 안내(03 5.5절)
  const info = useMemo(() => {
    if (!doc || dlg?.t !== "act") return null;
    const cur = doc.lines.find((l) => l.is_current);
    const after = doc.lines.filter((l) => cur && l.line_no > cur.line_no && l.line_kind !== "기안");
    const erp = doc.head.origin_kind === "연동";
    switch (dlg.kind) {
      case "승인": return after.length ? `다음 칸: ${after[0].line_kind} ${after[0].name}` : "이 승인으로 결재가 완료됩니다";
      case "전결": return (
        <>
          {doc.final_approve?.band_label && <div>{doc.final_approve.band_label}</div>}
          <div>{after.length ? `전결생략: ${after.map((l) => l.name).join(", ")}` : "이 전결로 결재가 완료됩니다"}</div>
        </>
      );
      case "반려": return erp ? "ERP 문서는 반려 상태가 되고 ERP에서 고쳐 다시 상신합니다" : null;
      case "회수": return erp ? "회수하면 ERP에서 다시 결재상신합니다" : "회수하면 다시 올릴 때 새 문서가 됩니다";
      default: return null;
    }
  }, [doc, dlg]);

  async function act(kind: OpinionKind, comment: string, opinion?: "동의" | "반대 의견") {
    if (!doc) return;
    try {
      const r = kind === "회수"
        ? await send<ActResult>("POST", `ap/docs/${encodeURIComponent(doc.doc_id)}/recall`, { reason: comment }, { ifMatch: doc.row_ver })
        : await send<ActResult>("POST", `ap/docs/${encodeURIComponent(doc.doc_id)}/actions`, { action: kind, comment, opinion }, { ifMatch: doc.row_ver });
      const erpDone = doc.head.origin_kind === "연동" && r.status === "완료" && (kind === "승인" || kind === "전결");
      notify(erpDone ? "ERP문서승인이 완료되었습니다." : DONE_TEXT[kind] ?? "처리되었습니다.");
      reloadCounts();
      await load();
    } catch (e) {
      if (isConflict(e)) {
        await load(); reloadCounts();
        throw new Error("다른 사람이 먼저 처리했습니다. 문서를 다시 읽었습니다.");
      }
      throw e;
    }
  }

  async function copy() {
    if (!doc) return;
    try {
      const r = await send<{ doc_seq: number }>("POST", `ap/docs/${encodeURIComponent(doc.doc_id)}/copy`);
      navigate(`/approval/compose/${r.doc_seq}`);
    } catch (e) { notify(errMsg(e), "error"); }
  }

  if (err) return <div className="p-4" data-screen="03-04"><p role="alert" className="mb-3">{err}</p><button className="btn" onClick={goList}>목록</button></div>;
  if (!doc) return <div className="p-4 text-ink-2" data-screen="03-04">불러오는 중입니다.</div>;

  const h = doc.head;
  const buttons = ACTION_BUTTONS.filter((b) => doc.buttons.includes(b));
  const ActionBar = ({ cls }: { cls: string }) => buttons.length === 0 ? null : (
    <div className={cls} role="group" aria-label="처리">
      {buttons.map((b) => (
        <button key={b} className={`btn ${b === "승인" || b === "전결" || b === "협조 확인" ? "btn-primary" : b === "반려" || b === "회수" ? "btn-danger" : ""}`}
          style={{ height: 30, minWidth: 62 }} onClick={() => setDlg({ t: "act", kind: b })}>{b}</button>
      ))}
    </div>
  );
  const toolBtns = (
    <>
      <button className="btn" onClick={goList}>목록</button>
      <button className="btn" onClick={() => setDlg({ t: "print" })}>인쇄</button>
      {(doc.tools.history || doc.history_allowed) && <button className="btn" onClick={() => setDlg({ t: "log" })}>열람이력</button>}
      {doc.tools.map && <button className="btn" onClick={() => setDlg({ t: "map" })}>문서연동맵</button>}
      {doc.tools.copy && <button className="btn" onClick={() => void copy()}>복사하여 작성</button>}
      {doc.tools.folder && <button className="btn" onClick={() => setDlg({ t: "folder" })}>개인문서함에 담기</button>}
    </>
  );

  return (
    <div className={`p-3 ${buttons.length ? "pb-16 md:pb-3" : ""}`} data-screen="03-04">
      {/* 머리 */}
      <header className="mb-2">
        <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="whitespace-nowrap rounded-sm border border-line bg-panel px-1.5 text-[12px] text-ink-2">{h.form_name}</span>
          <span className="text-ink-2">{h.doc_no_label}</span>
          <StatusBadge status={h.badge ?? h.status} />
          <GradeBadge grade={h.sec_grade} />
          {h.data_origin && h.data_origin !== "자사" && <Badge>{h.data_origin}</Badge>}
          <span className="text-[11px] text-ink-2">{h.doc_id}</span>
          {/* 좁은 화면: 도구 넷은 머리 오른쪽의 메뉴 하나로 접는다 */}
          <div className="relative ml-auto md:hidden">
            <button className="btn" aria-expanded={menu} onClick={() => setMenu((v) => !v)}>도구</button>
            {menu && <div className="absolute right-0 top-full z-30 flex w-[150px] flex-col gap-1 border border-line bg-panel p-1" onClick={() => setMenu(false)}>{toolBtns}</div>}
          </div>
        </div>
        <h1 className="break-all text-[17px] font-semibold">{h.title}</h1>
        <p className="mt-1 text-[12px] text-ink-2">기안자 {h.drafter_label}{h.submitted_at ? ` · 상신 ${fmtDateTime(h.submitted_at)}` : ""}{h.amount ? ` · 금액 ${Number(h.amount).toLocaleString("ko-KR")}원` : ""}</p>
      </header>

      {/* 도구와 처리 버튼(넓은 화면) */}
      <div className="mb-3 hidden flex-wrap items-center gap-1 md:flex">
        {toolBtns}
        {buttons.length > 0 && <span className="btn-sep" />}
        <ActionBar cls="flex gap-1" />
      </div>
      {doc.acting_notice && buttons.length > 0 && <div className="mb-3 border border-[#ecd9a0] bg-warn-soft px-2 py-1">{doc.acting_notice.text}</div>}

      <Section id="d-lines" title="결재선"><LinesView doc={doc} /></Section>

      <Section id="d-opinions" title="결재의견">
        {doc.opinions.length === 0 ? <div className="text-ink-2">결재의견이 없습니다.</div> : (
          <ul>
            {doc.opinions.map((o, i) => (
              <li key={i} className="flex flex-wrap items-baseline gap-x-2 border-b border-line-soft py-1">
                <b>{o.who}</b>
                {o.opposed && <Badge tone="danger">반대</Badge>}
                <span>{o.action}</span>
                <span className="text-[12px] text-ink-2">{fmtDateTime(o.acted_at)}</span>
                {o.comment && <span className="basis-full whitespace-pre-wrap break-words md:basis-auto">{o.comment}</span>}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section id="d-body" title="상신내용">
        <div className="relative">
          {doc.watermark_yn && doc.watermark_text && <Watermark text={doc.watermark_text} />}
          <BodyView body={doc.body} />
        </div>
        <h3 className="mb-1 mt-3 font-semibold">첨부</h3>
        <div className="relative">
          <AttachList docId={doc.doc_id} items={doc.attachments} group={doc.attachments[0]?.attach_group_seq} />
        </div>
        {doc.refs.length > 0 && (
          <>
            <h3 className="mb-1 mt-3 font-semibold">참조문서</h3>
            <ul className="border border-line bg-panel">
              {doc.refs.map((r, i) => (
                <li key={i} className="flex flex-wrap items-center gap-2 border-b border-line-soft px-2 py-1 last:border-b-0">
                  <span className="whitespace-nowrap rounded-sm border border-line px-1 text-[11px] text-ink-2">{r.form_name}</span>
                  {r.viewable
                    ? <><Link className="text-accent hover:underline" to={`/approval/docs/${encodeURIComponent(r.doc_id)}?from=ref`}>{r.title}</Link><span className="text-[12px] text-ink-2">{r.doc_id} · {r.status}</span></>
                    : <span className="text-ink-2">{r.label}</span>}
                </li>
              ))}
            </ul>
          </>
        )}
      </Section>

      {doc.erp && (
        <Section id="d-erp" title="ERP 처리 결과">
          {doc.erp.cancel_text && <div className="mb-1 text-danger">{doc.erp.cancel_text}</div>}
          {doc.erp.notify_text && <div className="mb-1 text-[#8a5a00]">{doc.erp.notify_text}{doc.erp.reject_reason ? ` (${doc.erp.reject_reason})` : ""}</div>}
          {doc.erp.waiting_text && <div className="text-ink-2">{doc.erp.waiting_text}</div>}
          {doc.erp.results.length > 0 && (
            <div className="overflow-x-auto border border-line bg-panel">
              <table className="w-full border-collapse text-left">
                <thead><tr className="bg-head">{["순번", "구분", "전표번호", "회계전표번호", "ERP 상태", "실패 사유", "회신 일시", "ERP 처리자"].map((c) => <th key={c} className="whitespace-nowrap border-b border-line px-2 py-1 font-semibold">{c}</th>)}</tr></thead>
                <tbody>
                  {doc.erp.results.map((r) => (
                    <tr key={r.reply_serl} className="border-b border-line-soft">
                      <td className="px-2 py-1">{r.reply_serl}</td>
                      <td className="px-2 py-1"><Badge tone={r.kind === "확정성공" ? "ok" : r.kind === "확정실패" ? "danger" : "neutral"}>{r.kind}</Badge></td>
                      <td className="px-2 py-1">{r.slip_no ?? ""}</td><td className="px-2 py-1">{r.acct_slip_no ?? ""}</td><td className="px-2 py-1">{r.erp_status ?? ""}</td>
                      <td className="px-2 py-1">{r.reason ?? ""}</td><td className="whitespace-nowrap px-2 py-1">{fmtDateTime(r.replied_at)}</td><td className="px-2 py-1">{r.erp_user_name ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      )}

      <Section id="d-comments" title="결재 댓글"><Comments docId={doc.doc_id} comments={doc.comments} onChanged={reloadComments} /></Section>

      {/* 좁은 화면: 처리 버튼은 화면 아래 띠에 늘 보인다 */}
      <ActionBar cls="fixed inset-x-0 bottom-0 z-40 flex justify-around gap-1 border-t border-line bg-panel px-2 py-2 md:hidden" />

      {dlg?.t === "act" && <OpinionDialog kind={dlg.kind} defaults={doc.comment_defaults} actingNotice={dlg.kind !== "회수" ? doc.acting_notice?.text : null} info={info}
        onSubmit={(c, o) => act(dlg.kind, c, o)} onClose={() => setDlg(null)} />}
      {dlg?.t === "print" && <PrintDialog doc={doc} onClose={() => setDlg(null)} />}
      {dlg?.t === "log" && <ViewLogDialog docId={doc.doc_id} onClose={() => setDlg(null)} />}
      {dlg?.t === "map" && <DocMapDialog docId={doc.doc_id} onClose={() => setDlg(null)} />}
      {dlg?.t === "folder" && <FolderPickDialog docId={doc.doc_id} onDone={(m) => notify(m)} onClose={() => setDlg(null)} />}
    </div>
  );
}
