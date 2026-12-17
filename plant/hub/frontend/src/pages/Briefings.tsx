// H03 아침 점검 결과(IT-OPS): 날짜별 브리핑, 근거 항목(자료 보관함 참조, 24시간 안), 모델 사용 여부(대체 경로면 표시).
// 저장된 본문은 가명 토큰(P001) 그대로이고, 사람에게 보일 때만 허브가 그 실행 범위의 대응표로 되돌린다(01 4.2절 ⑪).
// 그래서 서버가 되돌린 본문(`shown`)을 먼저 보이고, [저장된 본문] 탭으로 토큰 상태를 볼 수 있게 했다.
import { get, qs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { BriefingDetail, BriefingRow } from "../api";
import { pickSections, splitFindings, type Section } from "../lib/briefing";
import { dt } from "../lib/format";
import { Evidence, SectionView } from "../parts/Report";
import { Badge, Empty, ErrorLine, PageTitle, Tabs, useLoad } from "../parts/Parts";

const VIEWS = [{ key: "summary", label: "요약" }, { key: "systems", label: "시스템 현황" }, { key: "evidence", label: "근거 자료" }, { key: "stored", label: "저장 원문" }] as const;

export default function Briefings() {
  const { seq } = useParams();
  return seq ? <Detail key={seq} seq={Number(seq)} /> : <List />;
}

function List() {
  const navigate = useNavigate();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const list = useLoad(() => get<{ briefings: BriefingRow[] }>(`bf/briefings${qs({ from, to })}`), [from, to]);
  const rows = list.data?.briefings ?? [];
  return (
    <div>
      <PageTitle title="아침 점검">
        <input className="inp w-[150px]!" type="date" aria-label="부터" value={from} onChange={(e) => setFrom(e.target.value)} />
        <span className="text-ink-2">~</span>
        <input className="inp w-[150px]!" type="date" aria-label="까지" value={to} onChange={(e) => setTo(e.target.value)} />
      </PageTitle>
      <ErrorLine text={list.error} />
      {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "점검 결과가 없습니다."}</Empty> : (
        <table className="tbl">
          <thead><tr><th>날짜</th><th>메일</th><th>작성</th></tr></thead>
          <tbody>{rows.map((b) => (
            <tr key={b.briefing_seq} className="click" onClick={() => navigate(`/briefings/${b.briefing_seq}`)}>
              <td>{b.brief_date}</td><td><Badge name={b.send_result} /></td><td className="t">{dt(b.created_at)}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </div>
  );
}

function Detail({ seq }: { seq: number }) {
  const { data: d, error } = useLoad(() => get<BriefingDetail>(`bf/briefings/${seq}`), [seq]);
  const [tab, setTab] = useState<(typeof VIEWS)[number]["key"]>("summary");
  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;
  const [, ...body] = pickSections(d, tab === "stored" ? "stored" : "shown");
  const { findings, none, rest } = splitFindings(body.filter((s) => s.title !== "근거")); // `근거`는 메일에서 이 화면을 가리키는 글이다
  const isModel = (s: Section) => s.model || s.title.startsWith("[모델 의견]");
  const isLevel = (s: Section) => ["상", "중", "하", "조회 오류"].includes(s.title); // 꼴이 달라 표로 모으지 못한 구역
  return (
    <div>
      <PageTitle title={`아침 점검 ${d.brief_date}`} />
      {(d.shifted_days ?? 0) > 0 && (
        <p className="mb-2 text-[12px] text-ink-2">
          이 화면의 날짜는 실제 날짜입니다. 경보 조사 화면은 가상 회사 날짜(실제 날짜보다 {d.shifted_days}일 뒤)로 보입니다.
        </p>
      )}
      <Tabs items={VIEWS} on={tab} onPick={setTab} />
      {tab === "summary" && (
        <>
          {none && <Empty>확인할 항목이 없습니다.</Empty>}
          {findings.length > 0 && (
            <table className="tbl"><tbody>{findings.map((f, i) => (
              <tr key={i}><td className="w-[64px]"><Badge name={f.level} /></td><td className="w-[90px] whitespace-nowrap text-ink-2">{f.area}</td><td>{f.text}</td></tr>
            ))}</tbody></table>
          )}
          {rest.filter((s) => isLevel(s) || s.model).map((s, i) => <SectionView key={i} s={s} />)}
        </>
      )}
      {tab === "systems" && rest.filter((s) => !isModel(s) && !isLevel(s)).map((s, i) => <SectionView key={i} s={s} />)}
      {tab === "evidence" && <Evidence items={d.evidence} />}
      {tab === "stored" && body.map((s, i) => <SectionView key={i} s={s} />)}
    </div>
  );
}
