// 03-06 열람이력: 문서 열람 · 첨부 열람 · 인쇄 세 탭(03 5.6절). 기안자·결재자만 열 수 있고 서버가 판정한다.
import { get, Modal } from "@plant/ui";
import { useEffect, useState } from "react";
import { errMsg, fmtDateTime } from "../lib/format";
import { Badge } from "../parts/Badge";
import { TabStrip } from "../parts/TabStrip";

interface ViewLog {
  doc_id: string; title: string;
  views: { viewed_at: string; viewer_label: string; relation: string; path: string; result: string; deny_reason?: string | null }[];
  attachments: { viewed_at: string; name?: string; file_name: string; result: string }[];
  prints: { printed_at: string; label: string; seal_use_no?: string | null; watermark_yn: boolean; options?: string | null; pages?: number | null; result: string; deny_reason?: string | null }[];
}
type Tab = "문서 열람" | "첨부 열람" | "인쇄";

const Table = ({ heads, rows, empty }: { heads: string[]; rows: React.ReactNode[][]; empty: string }) => (
  <div className="overflow-x-auto border border-line">
    <table className="w-full border-collapse text-left">
      <thead><tr className="bg-head">{heads.map((h) => <th key={h} scope="col" className="whitespace-nowrap border-b border-line px-2 py-1 font-semibold">{h}</th>)}</tr></thead>
      <tbody>
        {rows.length === 0 && <tr><td colSpan={heads.length} className="px-2 py-4 text-center text-ink-2">{empty}</td></tr>}
        {rows.map((r, i) => <tr key={i} className="border-b border-line-soft">{r.map((c, j) => <td key={j} className="whitespace-nowrap px-2 py-1">{c}</td>)}</tr>)}
      </tbody>
    </table>
  </div>
);
const result = (r: string, why?: string | null) => (r === "거부" ? <Badge tone="danger" title={why ?? undefined}>거부{why ? ` · ${why}` : ""}</Badge> : r);

export function ViewLogDialog({ docId, onClose }: { docId: string; onClose: () => void }) {
  const [data, setData] = useState<ViewLog | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState<Tab>("문서 열람");
  useEffect(() => { get<ViewLog>(`ap/docs/${encodeURIComponent(docId)}/view-log`).then(setData).catch((e) => setErr(errMsg(e))); }, [docId]);
  return (
    <Modal title="열람이력" onClose={onClose} width={820} footer={<button className="btn" onClick={onClose}>닫기</button>}>
      {err && <div className="text-danger" role="alert">{err}</div>}
      {data && (
        <div className="space-y-2">
          <div><span className="text-ink-2">{data.doc_id}</span> · <b>{data.title}</b></div>
          <TabStrip<Tab> tabs={(["문서 열람", "첨부 열람", "인쇄"] as Tab[]).map((t) => ({ id: t, label: t }))} value={tab} onChange={setTab} />
          {tab === "문서 열람" && <Table heads={["열람 일시", "열람자", "관계", "경로", "결과"]} empty="열람 기록이 없습니다."
            rows={data.views.map((v) => [fmtDateTime(v.viewed_at), v.viewer_label, v.relation, v.path, result(v.result, v.deny_reason)])} />}
          {tab === "첨부 열람" && <Table heads={["일시", "사람", "파일명", "결과"]} empty="첨부 열람 기록이 없습니다."
            rows={data.attachments.map((a) => [fmtDateTime(a.viewed_at), a.name ?? "", a.file_name, a.result])} />}
          {tab === "인쇄" && <Table heads={["일시", "사람", "직인", "워터마크", "쪽 수", "결과"]} empty="인쇄 기록이 없습니다."
            rows={data.prints.map((p) => [fmtDateTime(p.printed_at), p.label, p.seal_use_no ?? "", p.watermark_yn ? "있음" : "없음", p.pages ?? "", result(p.result, p.deny_reason)])} />}
        </div>
      )}
    </Modal>
  );
}
