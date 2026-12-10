// P01-04 문서 뷰어 (01 5.38절, 7.10절).
// 서버가 워터마크를 넣은 쪽 이미지(PNG)만 보낸다. 원본 파일 주소는 화면이 알지 못한다.
// 인쇄·내려받기·공유 버튼이 없고, 길게 눌러 메뉴·끌어가기도 막는다(막는 장치의 본체는 서버다).
import { useEffect, useMemo, useState } from "react";
import { BigButton } from "./BigButton";
import { Keypad } from "./Keypad";
import { Modal } from "./Modal";
import { usePop } from "./context";
import { PopApiError, popGet, popPost, popQs, type PopDocRev } from "./api";

export interface DocViewerContext {
  /** 여는 쪽이 넘기는 맥락: 품목·공정·워크센터·종류·작업지시번호 등 (9.4절 쿼리) */
  item?: number | string;
  proc?: number | string;
  wc?: number | string;
  /** 처음 보일 문서종류(작업표준서 · 검사기준서 · 도면) */
  kind?: string;
  ctx?: string;
}

const KINDS = ["작업표준서", "검사기준서", "도면"];

export function DocViewer({ ctx, onClose }: { ctx: DocViewerContext; onClose: () => void }) {
  const { worker, terminal } = usePop();
  const [docs, setDocs] = useState<PopDocRev[] | null>(null);
  const [err, setErr] = useState("");
  const [kind, setKind] = useState(ctx.kind ?? "");
  const [revSeq, setRevSeq] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [sheet, setSheet] = useState("");
  const [zoom, setZoom] = useState(1);
  const [extractToken, setExtractToken] = useState("");
  const [foremanOpen, setForemanOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    popGet<{ docs: PopDocRev[] }>(`/docs${popQs({ item: ctx.item, proc: ctx.proc, wc: ctx.wc, kind: ctx.kind, ctx: ctx.ctx })}`)
      .then((r) => {
        if (!alive) return;
        setDocs(r.docs);
        const first = r.docs.find((d) => !ctx.kind || d.doc_kind === ctx.kind) ?? r.docs[0];
        if (first) { setKind(first.doc_kind); setRevSeq(first.rev_seq); }
      })
      .catch((e) => { if (alive) setErr(e instanceof PopApiError ? e.message : "문서를 받지 못했습니다."); });
    return () => { alive = false; };
  }, [ctx.item, ctx.proc, ctx.wc, ctx.kind, ctx.ctx]);

  // 맥락에 맞는 문서가 있는 종류의 탭만 보인다
  const kinds = useMemo(() => KINDS.filter((k) => docs?.some((d) => d.doc_kind === k)), [docs]);
  const list = useMemo(() => (docs ?? []).filter((d) => d.doc_kind === kind), [docs, kind]);
  const cur = docs?.find((d) => d.rev_seq === revSeq) ?? null;

  const select = (d: PopDocRev) => { setRevSeq(d.rev_seq); setPage(1); setSheet(d.sheets?.[0] ?? ""); setZoom(1); setExtractToken(""); };
  const canShow = cur && (cur.view_result === "허용" || (cur.view_result === "발췌본" && extractToken));
  // 화면에서 한 번 더 덮는 워터마크: 서버 문구가 있으면 그것, 없으면 누가 어느 단말에서 보는지
  const markText = cur?.watermark ?? `${worker.name} ${worker.emp_no} ${terminal.term.term_no}`;
  // kind는 필수다: 표준류 개정과 도면 개정의 키가 다른 표라 rev_seq만으로는 문서를 가리지 못한다(백엔드-약속 2절)
  const src = cur ? `/api/v1/pop/docs/${cur.rev_seq}/pages/${page}${popQs({ kind: cur.doc_kind, sheet, confirm_token: extractToken, ctx: ctx.ctx })}` : "";

  return (
    <Modal title="문서 뷰어" wide onClose={onClose}
      footer={
        <>
          {cur?.view_result === "발췌본" && !extractToken && <BigButton onClick={() => setForemanOpen(true)}>반장 확인</BigButton>}
          <BigButton onClick={onClose}>닫기</BigButton>
        </>
      }
    >
      {err && <div role="alert" className="text-red-700">{err}</div>}
      {!err && docs === null && <div>문서를 불러오는 중입니다.</div>}
      {docs && docs.length === 0 && <div>볼 수 있는 문서가 없습니다.</div>}
      {docs && docs.length > 0 && (
        <div className="flex flex-col gap-3">
          <div className="flex gap-2">
            {kinds.map((k) => (
              <BigButton key={k} tone={k === kind ? "primary" : "neutral"} onClick={() => { setKind(k); const f = docs.find((d) => d.doc_kind === k); if (f) select(f); }}>{k}</BigButton>
            ))}
          </div>
          <div className="overflow-auto rounded border border-slate-300">
            <table className="w-full text-lg">
              <thead className="bg-slate-100 text-left"><tr><th className="p-2">문서번호</th><th>제목</th><th>Rev</th><th>시행일</th><th>등급</th></tr></thead>
              <tbody>
                {list.map((d) => (
                  <tr key={d.rev_seq} onClick={() => select(d)} className={`cursor-pointer border-t border-slate-200 ${d.rev_seq === revSeq ? "bg-sky-100" : ""}`}>
                    <td className="p-2">{d.doc_no}</td><td>{d.title}</td><td>{d.rev}</td><td>{d.effective_date}</td>
                    <td><span className="rounded bg-slate-200 px-2 text-base">{d.sec_grade}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {cur && (
            <div className="flex flex-wrap items-center gap-2">
              <BigButton disabled={page <= 1} onClick={() => setPage(page - 1)}>이전 쪽</BigButton>
              <span className="px-2">{page} / {cur.page_count}</span>
              <BigButton disabled={page >= cur.page_count} onClick={() => setPage(page + 1)}>다음 쪽</BigButton>
              <BigButton onClick={() => setZoom(Math.max(0.5, zoom - 0.25))}>축소</BigButton>
              <BigButton onClick={() => setZoom(Math.min(3, zoom + 0.25))}>확대</BigButton>
              {cur.sheets && cur.sheets.length > 0 && (
                <span className="ml-2 flex gap-1">
                  {cur.sheets.map((s) => (
                    <BigButton key={s} tone={s === sheet ? "primary" : "neutral"} onClick={() => { setSheet(s); setPage(1); }}>{s}</BigButton>
                  ))}
                </span>
              )}
            </div>
          )}

          <div className="relative max-h-[50vh] overflow-auto rounded border border-slate-400 bg-slate-200" onContextMenu={(e) => e.preventDefault()}>
            {cur && cur.view_result === "거부" && <div className="p-6 text-red-700">볼 수 없는 문서입니다.{cur.reason ? ` (${cur.reason})` : ""}</div>}
            {cur && cur.view_result === "발췌본" && !extractToken && <div className="p-6">발췌본은 반장 확인 뒤에 볼 수 있습니다.</div>}
            {canShow && (
              <div className="relative inline-block" style={{ width: `${zoom * 100}%` }}>
                <img src={src} alt={`${cur.title} ${page}쪽`} draggable={false} className="block w-full" />
                {/* 화면 덮개 워터마크: 눌러도 아래 이미지에 닿지 않고, 그림 위에 반복해서 깔린다 */}
                <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden opacity-20">
                  <div className="-rotate-30 grid gap-16 text-2xl font-bold text-slate-700" style={{ gridTemplateColumns: "repeat(4, max-content)", width: "200%", marginLeft: "-40%", marginTop: "10%" }}>
                    {Array.from({ length: 40 }, (_, i) => <span key={i} className="whitespace-nowrap">{markText}</span>)}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {foremanOpen && cur && (
        <ForemanConfirm
          revSeq={cur.rev_seq}
          onCancel={() => setForemanOpen(false)}
          onOk={(token) => { setExtractToken(token); setForemanOpen(false); }}
        />
      )}
    </Modal>
  );
}

/** 반장 확인: 사번 + PIN. 서버가 기능 `POP.DOC.EXTRACT`와 단말 작업반 범위를 본다(9.5절 foreman-confirm). */
function ForemanConfirm({ revSeq, onOk, onCancel }: { revSeq: number; onOk: (token: string) => void; onCancel: () => void }) {
  const [empNo, setEmpNo] = useState("");
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true); setErr("");
    try {
      const r = await popPost<{ ok: boolean; reason?: string; confirm_token?: string }>("/auth/foreman-confirm", { emp_no: empNo, pin, func_cd: "POP.DOC.EXTRACT", rev_seq: revSeq });
      if (r.ok && r.confirm_token) onOk(r.confirm_token); else setErr(r.reason ?? "확인하지 못했습니다.");
    } catch (e) { setErr(e instanceof PopApiError ? e.message : "확인하지 못했습니다."); }
    finally { setBusy(false); setPin(""); }
  };
  return (
    <Modal title="반장 확인" footer={<BigButton onClick={onCancel}>취소</BigButton>}>
      <div className="flex flex-col items-center gap-3">
        <Keypad label="반장 사번" value={empNo} onChange={setEmpNo} maxLength={20} disabled={busy} />
        <Keypad label="반장 PIN" value={pin} onChange={setPin} maxLength={6} mask onEnter={() => void go()} disabled={busy || !empNo} />
        {err && <div role="alert" className="font-semibold text-red-700">{err}</div>}
      </div>
    </Modal>
  );
}
