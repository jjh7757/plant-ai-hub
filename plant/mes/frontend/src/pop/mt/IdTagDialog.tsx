// P03-09 자재식별 창 (03 5.10절). 머리 띠의 [자재식별] 버튼이 연다.
//  탭 [수령 대기]: 이 공장의 출고 통지(수령대기·수령). 버튼 [수령 확인] [식별표 발행] [성적서 보기]
//  탭 [식별표]: 열린 식별표(발행·대조완료·불일치). 버튼 [라벨 출력] [용해번호 대조] [위치] [성적서 보기]
//  QR·바코드: 스캐너가 글자를 보내면(Enter) 서버가 식별표를 풀어 그 행을 고른다(`GET /mt/scan`).
// 기능 권한은 서버가 막는다. 버튼은 작업자의 기능 목록(`worker.funcs`)에 있을 때만 켠다.
import { useCallback, useEffect, useMemo, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { CertViewer } from "./CertViewer";
import { IssueDialog } from "./IssueDialog";
import { VerifyDialog } from "./VerifyDialog";
import { errMsg, getIssues, getTags, printBlob, printTagLabel, receiveIssue, scanCode, setLocation, type IssueRow, type TagRow, type VerifyResult } from "./mtApi";

type Tab = "issues" | "tags";
type Sub =
  | { kind: "issue"; issue: IssueRow }
  | { kind: "verify"; tag: TagRow }
  | { kind: "cert"; issueSeq: number }
  | { kind: "location"; tag: TagRow }
  | null;

const CERT_LABEL: Record<IssueRow["cert_state"], string> = { 없음: "없음", 대기: "가져오는 중", 완료: "완료", 실패: "실패" };

export function IdTagDialog({ onClose }: PopDialogProps) {
  const { worker } = usePop();
  const can = (fn: string) => worker.funcs.includes(fn);
  const [tab, setTab] = useState<Tab>("issues");
  const [issues, setIssues] = useState<IssueRow[] | null>(null);
  const [tags, setTags] = useState<TagRow[] | null>(null);
  const [selIssue, setSelIssue] = useState<number | null>(null);
  const [selTag, setSelTag] = useState<number | null>(null);
  const [sub, setSub] = useState<Sub>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [scan, setScan] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [a, b] = await Promise.all([getIssues(), getTags()]);
      setIssues(a); setTags(b); setErr("");
    } catch (e) { setErr(errMsg(e, "목록을 받지 못했습니다.")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const issue = useMemo(() => issues?.find((i) => i.issue_seq === selIssue) ?? null, [issues, selIssue]);
  const tag = useMemo(() => tags?.find((t) => t.tag_seq === selTag) ?? null, [tags, selTag]);

  const run = async (fn: () => Promise<string | void>) => {
    setBusy(true); setErr(""); setMsg("");
    try { const m = await fn(); if (m) setMsg(m); await load(); }
    catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  };

  const doReceive = () => issue && run(async () => {
    const r = await receiveIssue(issue.issue_seq);
    return `${issue.erp_out_no}-${issue.erp_out_serl}: ${r.recv_status_name}${r.warnings.length ? ` (${r.warnings.join(" ")})` : ""}`;
  });

  const doPrint = () => tag && run(async () => {
    const { blob, count } = await printTagLabel(tag.tag_seq);
    printBlob(blob);
    return `${tag.tag_no} 라벨을 출력합니다${count > 1 ? ` (재출력 ${count - 1})` : ""}. 실물에 붙이십시오.`;
  });

  const doScan = async () => {
    const code = scan.trim();
    if (!code) return;
    setScan(""); setErr(""); setMsg("");
    try {
      const r = await scanCode(code);
      if (r.kind !== "식별표") { setErr(`${r.kind} ${r.no}입니다. 자재식별에서는 식별표를 읽으세요.`); return; }
      await load();
      setTab("tags"); setSelTag(r.seq); setMsg(`식별표 ${r.no}을(를) 골랐습니다.`);
    } catch (e) { setErr(errMsg(e, "읽은 코드를 찾지 못했습니다.")); }
  };

  const th = "px-2 py-2 text-left text-base font-semibold text-slate-600";
  const td = "px-2 py-2 align-top";
  const rowCls = (on: boolean) => `cursor-pointer border-t border-slate-200 ${on ? "bg-sky-100" : "active:bg-slate-100"}`;

  return (
    <>
      <Modal title="자재식별" wide footer={<BigButton onClick={onClose}>닫기</BigButton>}>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <BigButton tone={tab === "issues" ? "primary" : "neutral"} onClick={() => setTab("issues")}>수령 대기 {issues ? `(${issues.length})` : ""}</BigButton>
          <BigButton tone={tab === "tags" ? "primary" : "neutral"} onClick={() => setTab("tags")}>식별표 {tags ? `(${tags.length})` : ""}</BigButton>
          <input
            value={scan}
            onChange={(e) => setScan(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void doScan(); }}
            placeholder="QR·바코드를 읽으면 여기에 들어옵니다"
            aria-label="QR·바코드 읽기"
            className="ml-auto h-14 w-72 rounded-lg border-2 border-slate-400 px-3 text-xl"
          />
          <BigButton onClick={() => void doScan()} disabled={!scan.trim()}>읽기</BigButton>
        </div>
        {msg && <div role="status" className="mb-2 rounded bg-emerald-50 px-3 py-2 text-emerald-800">{msg}</div>}
        {err && <div role="alert" className="mb-2 rounded bg-red-50 px-3 py-2 text-red-700">{err}</div>}

        {tab === "issues" && (
          <>
            <div className="max-h-[50vh] overflow-auto rounded border border-slate-300">
              <table className="w-full text-lg">
                <thead className="sticky top-0 bg-slate-100">
                  <tr><th className={th}>출고일</th><th className={th}>출고번호-행</th><th className={th}>작업지시</th><th className={th}>품명·규격</th><th className={th}>LotNo</th><th className={th}>용해번호(ERP)</th><th className={th}>수량</th><th className={th}>성적서</th><th className={th}>구분</th><th className={th}>상태</th></tr>
                </thead>
                <tbody>
                  {(issues ?? []).map((i) => (
                    <tr key={i.issue_seq} onClick={() => setSelIssue(i.issue_seq)} className={rowCls(i.issue_seq === selIssue)}>
                      <td className={td}>{i.out_date}</td>
                      <td className={td}>{i.erp_out_no}-{i.erp_out_serl}{i.mine && <span className="ml-1 rounded bg-sky-600 px-1 text-sm text-white">우리 반</span>}</td>
                      <td className={td}>{i.erp_wo_no ?? ""}</td>
                      <td className={td}>{i.item_name} <span className="text-base text-slate-500">{i.spec}</span></td>
                      <td className={td}>{i.lot_no}</td>
                      <td className={td}>{i.heat_no ?? ""}</td>
                      <td className={`${td} text-right`}>{i.qty} {i.unit_cd}<div className="text-sm text-slate-500">미식별 {i.untagged_qty}</div></td>
                      <td className={`${td} ${i.cert_state === "실패" ? "text-red-700" : ""}`}>{CERT_LABEL[i.cert_state]}</td>
                      <td className={td}>{i.recv_kind_name}</td>
                      <td className={td}>{i.recv_status_name}</td>
                    </tr>
                  ))}
                  {issues && issues.length === 0 && <tr><td colSpan={10} className="px-3 py-6 text-center text-slate-400">수령할 출고 통지가 없습니다.</td></tr>}
                </tbody>
              </table>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <BigButton tone="primary" disabled={busy || !issue || issue.recv_status_name !== "수령대기" || !can("MT.RECEIVE")} onClick={() => void doReceive()}>수령 확인</BigButton>
              <BigButton disabled={busy || !issue || issue.recv_status_name !== "수령" || issue.recv_kind_name === "사내제작품" || !can("MT.RECEIVE")} onClick={() => issue && setSub({ kind: "issue", issue })}>식별표 발행</BigButton>
              <BigButton disabled={!issue || issue.cert_state === "없음"} onClick={() => issue && setSub({ kind: "cert", issueSeq: issue.issue_seq })}>성적서 보기</BigButton>
              {issue?.recv_kind_name === "사내제작품" && <span className="self-center text-base text-slate-600">사내제작품은 수령 확인만 하면 식별완료입니다.</span>}
            </div>
          </>
        )}

        {tab === "tags" && (
          <>
            <div className="max-h-[50vh] overflow-auto rounded border border-slate-300">
              <table className="w-full text-lg">
                <thead className="sticky top-0 bg-slate-100">
                  <tr><th className={th}>식별표 번호</th><th className={th}>품명</th><th className={th}>LotNo</th><th className={th}>용해번호(ERP)</th><th className={th}>수량</th><th className={th}>남은 수량</th><th className={th}>상태</th><th className={th}>위치</th><th className={th}>출력</th></tr>
                </thead>
                <tbody>
                  {(tags ?? []).map((t) => (
                    <tr key={t.tag_seq} onClick={() => setSelTag(t.tag_seq)} className={rowCls(t.tag_seq === selTag)}>
                      <td className={td}>{t.tag_no}</td>
                      <td className={td}>{t.item_name}</td>
                      <td className={td}>{t.lot_no}</td>
                      <td className={td}>{t.heat_no ?? ""}</td>
                      <td className={`${td} text-right`}>{t.qty} {t.unit_cd}</td>
                      <td className={`${td} text-right`}>{t.remain_qty}</td>
                      <td className={`${td} ${t.status_name === "불일치" ? "font-bold text-red-700" : ""}`}>{t.status_name}</td>
                      <td className={td}>{t.location ?? ""}</td>
                      <td className={td}>{t.print_count}회</td>
                    </tr>
                  ))}
                  {tags && tags.length === 0 && <tr><td colSpan={9} className="px-3 py-6 text-center text-slate-400">열린 식별표가 없습니다.</td></tr>}
                </tbody>
              </table>
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <BigButton tone="primary" disabled={busy || !tag || !can("MT.RECEIVE")} onClick={() => void doPrint()}>라벨 출력</BigButton>
              <BigButton tone="primary" disabled={busy || !tag || !["발행", "대조완료"].includes(tag.status_name) || !can("MT.HEAT.VERIFY")} onClick={() => tag && setSub({ kind: "verify", tag })}>용해번호 대조</BigButton>
              <BigButton disabled={busy || !tag || !can("MT.RECEIVE")} onClick={() => tag && setSub({ kind: "location", tag })}>위치</BigButton>
              <BigButton disabled={!tag?.issue_seq} onClick={() => tag?.issue_seq && setSub({ kind: "cert", issueSeq: tag.issue_seq })}>성적서 보기</BigButton>
              {tag?.status_name === "불일치" && <span className="self-center text-base text-red-700">불일치 식별표입니다. 품질책임자가 [불일치 해제]를 해야 다시 대조합니다.</span>}
            </div>
          </>
        )}
      </Modal>

      {sub?.kind === "issue" && (
        <IssueDialog
          issue={sub.issue}
          onClose={() => setSub(null)}
          onDone={(nos) => { setSub(null); setTab("tags"); void run(async () => `식별표 ${nos.length}장을 발행했습니다: ${nos.join(", ")}. 라벨을 출력해 실물에 붙이십시오.`); }}
        />
      )}
      {sub?.kind === "verify" && (
        <VerifyDialog
          tag={sub.tag}
          onClose={() => setSub(null)}
          onDone={(r: VerifyResult) => { setSub(null); void run(async () => (r.matched ? `${r.tag_no}: 용해번호가 일치합니다(대조완료).` : `${r.tag_no}: 용해번호가 일치하지 않습니다. 이 자재는 쓸 수 없고 품질책임자에게 알렸습니다.`)); }}
        />
      )}
      {sub?.kind === "cert" && (
        <Modal title="자재 성적서" wide onClose={() => setSub(null)}>
          <CertViewer issueSeq={sub.issueSeq} />
        </Modal>
      )}
      {sub?.kind === "location" && <LocationDialog tag={sub.tag} onClose={() => setSub(null)} onDone={(t, loc) => { setSub(null); void run(async () => `${t.tag_no} 위치: ${loc || "(비움)"}`); }} />}
    </>
  );
}

const KEYS = ["1234567890", "QWERTYUIOP", "ASDFGHJKL-", "ZXCVBNM./"];

function LocationDialog({ tag, onClose, onDone }: { tag: TagRow; onClose: () => void; onDone: (t: TagRow, loc: string) => void }) {
  const [loc, setLoc] = useState(tag.location ?? "");
  const [err, setErr] = useState("");
  const save = async () => {
    try { await setLocation(tag.tag_seq, loc.trim()); onDone(tag, loc.trim()); }
    catch (e) { setErr(errMsg(e)); }
  };
  return (
    <Modal title={`보관 위치 — ${tag.tag_no}`} footer={<><BigButton onClick={onClose}>닫기</BigButton><BigButton tone="primary" onClick={() => void save()}>저장</BigButton></>}>
      <input value={loc} maxLength={50} onChange={(e) => setLoc(e.target.value)} aria-label="보관 위치" className="mb-3 h-14 w-full rounded-lg border-2 border-slate-400 px-3 text-2xl" placeholder="예 용접 1작업장 자재 랙 R-1" />
      <div className="space-y-2">
        {KEYS.map((row) => (
          <div key={row} className="flex justify-center gap-2">
            {row.split("").map((c) => <BigButton key={c} className="h-12 w-12 px-0 text-xl" onClick={() => setLoc((v) => (v + c).slice(0, 50))}>{c}</BigButton>)}
          </div>
        ))}
        <div className="flex justify-center gap-2">
          <BigButton className="h-12 px-6 text-lg" onClick={() => setLoc((v) => (v + " ").slice(0, 50))}>띄어쓰기</BigButton>
          <BigButton tone="ghost" className="h-12 px-6 text-lg" onClick={() => setLoc((v) => v.slice(0, -1))}>지움</BigButton>
          <BigButton tone="ghost" className="h-12 px-6 text-lg" onClick={() => setLoc("")}>전부 지움</BigButton>
        </div>
      </div>
      {err && <div role="alert" className="mt-3 text-red-700">{err}</div>}
    </Modal>
  );
}
