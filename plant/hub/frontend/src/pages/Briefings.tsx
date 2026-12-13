// H03 아침 점검 결과(IT-OPS): 날짜별 브리핑, 근거 항목(자료 보관함 참조, 24시간 안), 모델 사용 여부(대체 경로면 표시).
// 저장된 본문은 가명 토큰(P001) 그대로이고, 사람에게 보일 때만 허브가 그 실행 범위의 대응표로 되돌린다(01 4.2절 ⑪).
// 그래서 서버가 되돌린 본문(`shown`)을 먼저 보이고, [저장된 본문]으로 토큰 상태를 볼 수 있게 했다.
import { get, qs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { BriefingDetail, BriefingRow } from "../api";
import { pickSections, usedFallback, type View } from "../lib/briefing";
import { dt } from "../lib/format";
import { EvidenceTable, SectionView } from "../parts/Report";
import { Badge, Card, Empty, ErrorLine, PageTitle, useLoad } from "../parts/Parts";

export default function Briefings() {
  const { seq } = useParams();
  const navigate = useNavigate();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const list = useLoad(() => get<{ briefings: BriefingRow[] }>(`bf/briefings${qs({ from, to })}`), [from, to]);
  const rows = list.data?.briefings ?? [];
  const current = seq ? Number(seq) : rows[0]?.briefing_seq;
  return (
    <div>
      <PageTitle id="H03" title="아침 점검 결과">
        <label className="flex items-center gap-1">기간 <input className="inp w-[130px]" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <span>~</span>
        <input className="inp w-[130px]" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      </PageTitle>
      <ErrorLine text={list.error} />
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[300px_1fr]">
        <Card title="날짜별">
          {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "브리핑이 없습니다."}</Empty> : (
            <table className="tbl">
              <tbody>
                {rows.map((b) => (
                  <tr key={b.briefing_seq} className={`click ${b.briefing_seq === current ? "sel" : ""}`} onClick={() => navigate(`/briefings/${b.briefing_seq}`)}>
                    <td>
                      <div className="font-semibold">{b.brief_date}</div>
                      <div className="text-[12px] text-ink-2">{dt(b.created_at)} · 근거 {b.ref_count}</div>
                    </td>
                    <td className="text-right">
                      {b.model_used ? <span className="badge badge-info">모델</span> : <span className="badge badge-warn">대체 경로</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        {current ? <Detail key={current} seq={current} /> : <div />}
      </div>
    </div>
  );
}

function Detail({ seq }: { seq: number }) {
  const { data: d, error } = useLoad(() => get<BriefingDetail>(`bf/briefings/${seq}`), [seq]);
  const [view, setView] = useState<View>("shown");
  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;
  const sections = pickSections(d, view);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <Card title={`브리핑 ${d.brief_date}`}
        right={<>
          <div className="tab-strip" role="tablist">
            <button role="tab" aria-selected={view === "shown"} className={`tab ${view === "shown" ? "on" : ""}`} onClick={() => setView("shown")}>되돌린 본문</button>
            <button role="tab" aria-selected={view === "stored"} className={`tab ${view === "stored" ? "on" : ""}`} onClick={() => setView("stored")}>저장된 본문(가명 토큰)</button>
          </div>
        </>}>
        <div className="mb-2 flex flex-wrap items-center gap-1 text-[12px]">
          {usedFallback(d) ? <span className="badge badge-warn">대체 경로: 모델을 쓰지 않았습니다</span> : <span className="badge badge-info">모델 의견 포함</span>}
          <Badge name={d.send_result}>메일 {d.send_result}</Badge>
          <span className="text-ink-2">받는 사람 {d.recipients.join(", ") || "없음"} · 실행 {d.run_id} · {d.agent_cd}</span>
          {view === "shown" && <span className="text-ink-2">· 되돌린 토큰 {d.revealed_tokens}개{d.revealed_tokens === 0 ? "(대응표가 지났거나 토큰이 없음)" : ""}</span>}
        </div>
        {sections.map((s, i) => <SectionView key={i} s={s} first={i === 0} />)}
      </Card>
      <Card title={`근거 항목 ${d.evidence.length}건`} right={<span className="text-[12px] text-ink-2">자료 보관함은 24시간 뒤 지워집니다</span>}>
        {d.evidence.length === 0 ? <Empty>에이전트가 근거 참조를 붙이지 않았습니다.</Empty> : <EvidenceTable items={d.evidence} />}
      </Card>
    </div>
  );
}
