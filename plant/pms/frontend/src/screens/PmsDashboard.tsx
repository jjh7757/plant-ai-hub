// 06-01 종합 대시보드·06-02 프로젝트 대시보드·06-03 개인 대시보드 (설계서 06 5.1·5.5절). 세 화면이 같은 컴포넌트를 쓰고 화면 ID로 구분한다.
// 자료의 모양은 백엔드 `rp/screens/s0601~s0603.py` 머리 주석이 정답이다. 응답에 없거나 빈 구역은 "자료 없음"으로 비워 두고, 값이 null(권한으로 가림)인 카드는 `***`.
// 안전장치는 서버가 건다: 이 화면은 조회만 하고, 열 화면의 권한은 대상 화면의 서버가 다시 판정한다.
import { ApiError, post, resolveDefaults, useAuth, useShell, type CustomScreenProps, type Json, type QueryResponse } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { AssignRow } from "../logic/assign";
import { colorOf, STATUS_COLOR } from "../logic/charts";
import {
  cardText, dashKind, donutSliceTarget, drillTarget, gateRowTarget, issueSliceTarget, monthSegmentTarget, otdPointTarget, overrunTarget,
  pctText, planTaskTarget, projectTarget, riskRowTarget, scurveTarget, taskDetailTarget, taskStatusTarget, unitTarget, type DashKind,
} from "../logic/dash";
import { canOpen, toOpenRequest, type ScreenTarget } from "../logic/target";
import { CondBar, monthRangeDefaults } from "./CondBar";
import { AssignMini } from "./parts/AssignMini";
import { HBars, LineChart, Legend, VBars, type BarRow, type BarSeries } from "./parts/Bars";
import { Donut } from "./parts/Donut";
import { RiskMatrix } from "./parts/RiskMatrix";
import { SCurve } from "./parts/SCurve";
import { Badge, Empty, Section } from "./parts/Section";
import { columnsOf, SimpleTable, type TableCol } from "./parts/SimpleTable";
import { StageCards } from "./parts/StageCards";
import { StatCard } from "./parts/StatCard";
import { WarningStrip } from "./parts/WarningStrip";
import { useExcel } from "./useExcel";

type Rows = Json[];
interface Ctx {
  head: Json;
  rows: (id: string) => Rows;
  go: (t: ScreenTarget | null) => void;
  can: (t: ScreenTarget | null) => boolean;
  drill: unknown;
  sheetCols: (id: string) => import("@plant/ui").Field[] | undefined;
}

const str = (v: unknown) => (v == null ? "" : String(v));
const numOf = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const STATE_SERIES: BarSeries[] = [
  { key: "wait", label: "시작전", color: STATUS_COLOR.wait! }, { key: "running", label: "진행중", color: STATUS_COLOR.running! },
  { key: "delay", label: "지연", color: STATUS_COLOR.delay! }, { key: "done", label: "완료", color: STATUS_COLOR.done! },
];
const STATUS_TONE: Record<string, "red" | "green" | "blue" | "gray" | "orange"> = { 지연: "red", 진행중: "green", 시작전: "gray", 종료: "blue", 홀드: "orange", 완료: "blue" };
const JUDGE_TONE: Record<string, "red" | "green" | "blue" | "gray" | "orange" | "yellow"> = { 지연: "red", 위험: "orange", 주의: "yellow", 예정: "gray", 정상: "green", 납품: "blue" };

export default function PmsDashboard({ def, auth, apiPrefix, openCond, fixedCond }: CustomScreenProps) {
  const { user } = useAuth();
  const shell = useShell();
  const excel = useExcel(apiPrefix, () => cond, "종합 대시보드.xlsx");
  // 06-02의 `baseline`은 S-Curve의 기준선 선택 상자로 따로 받으므로 조건 줄에서 뺀다.
  const condFields = useMemo(() => (def.cond ?? []).filter((f) => f.name !== "baseline"), [def.cond]);
  const todayStr = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const [cond, setCond] = useState<Json>(() => ({ ...monthRangeDefaults(condFields, resolveDefaults(condFields, user), todayStr), ...(openCond ?? {}), ...(fixedCond ?? {}) }));
  const [res, setRes] = useState<{ head: Json; sheets: QueryResponse["sheets"] } | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const kind: DashKind = dashKind(def.program_id, res?.head);

  const query = useCallback(async (c: Json, quiet = false) => {
    const missing = condFields.find((f) => f.required && (c[f.name] === undefined || c[f.name] === null || c[f.name] === ""));
    if (missing) { if (!quiet) setErr(`${missing.label}을(를) 먼저 고르세요.`); return; }
    setBusy(true); setErr("");
    try {
      const r = await post<QueryResponse>(`${apiPrefix}/query`, { cond: { ...c, ...(fixedCond ?? {}) } });
      setRes({ head: r.head ?? {}, sheets: r.sheets ?? {} });
    } catch (e) { setErr(e instanceof ApiError ? e.message : "조회하지 못했습니다."); }
    finally { setBusy(false); }
  }, [apiPrefix, condFields, fixedCond]);

  // 열릴 때 바로 조회한다(06-02는 프로젝트가 채워져 있을 때만: Drill-Through·메뉴 고정 조건으로 열린 경우).
  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; void query(cond, true); } }, [cond, query]);

  const ctx: Ctx = {
    head: res?.head ?? {},
    rows: (id) => res?.sheets?.[id]?.rows ?? [],
    drill: res?.head?.drill,
    go: (t) => { if (t) shell.openScreen(toOpenRequest(t)); },
    can: (t) => canOpen(shell.menu, t),
    sheetCols: (id) => def.sheets?.find((s) => s.id === id)?.columns,
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 p-2">
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="버튼 줄">
        <button className="btn btn-primary" disabled={busy} onClick={() => void query(cond)}>조회</button>
        {kind === "overview" && (
          <>
            <span className="btn-sep" />
            <button className="btn" onClick={() => window.print()}>인쇄</button>
            <button className="btn" disabled={!auth.can_excel} onClick={() => void excel.run()} title={auth.can_excel ? "전체 프로젝트 현황 목록을 내려받습니다" : "엑셀 권한이 없습니다"}>Excel</button>
          </>
        )}
        <span className="flex-1" />
        {busy && <span className="text-ink-2">처리 중...</span>}
      </div>
      {excel.dialog}

      {condFields.length > 0 && (
        <CondBar fields={condFields} cond={cond} programId={def.program_id} readonlyNames={Object.keys(fixedCond ?? {})}
          onChange={(p) => setCond((c) => ({ ...c, ...p }))} onQuery={() => void query(cond)} />
      )}
      {err && <div className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger" role="alert">{err}</div>}

      <div className="min-h-0 flex-1 overflow-auto">
        {!res && !err && <div className="p-4 text-ink-2">{condFields.some((f) => f.required) ? "조건을 고르고 조회하세요." : "불러오는 중..."}</div>}
        {res && kind === "overview" && <Overview c={ctx} />}
        {res && kind === "project" && <Project c={ctx} onBaseline={(bl) => { const n = { ...cond, baseline: bl }; setCond(n); void query(n); }} baseline={str(cond.baseline) || str(res.head.baseline)} />}
        {res && kind === "personal" && <Personal c={ctx} />}
      </div>
    </div>
  );
}

const Grid = ({ cols, children }: { cols: 2 | 3; children: ReactNode }) => (
  <div className={`grid gap-2 ${cols === 2 ? "lg:grid-cols-2" : "lg:grid-cols-3"}`}>{children}</div>
);

// ================================================================ 06-01 종합 대시보드

function Overview({ c }: { c: Ctx }) {
  const h = c.head;
  const dr = (k: string) => drillTarget(c.drill, k);
  const card = (key: string, label: string, valueKey: string, subKey: string, deltaKey: string | null, polarity: "up-good" | "up-bad" | "neutral", link?: { label: string; onClick: () => void; disabled?: boolean }) => {
    const t = dr(key);
    return { t, el: <StatCard key={key} label={label} value={h[valueKey]} sub={str(h[subKey])} delta={deltaKey ? h[deltaKey] : undefined} polarity={polarity}
      onClick={() => c.go(t)} disabled={!c.can(t)} link={link} /> };
  };
  const urgent = dr("st_delay_urgent");
  const urgentN = numOf(h.st_delay_urgent);
  const issueUrgent = dr("issue_urgent");
  const otd = dr("otd");
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-x-4 text-ink-2" aria-label="집계 기준">
        <span>{str(h.base_text) || "집계 기준 없음"}</span>
        {!!h.fail_text && <span className="font-semibold text-danger">{str(h.fail_text)}</span>}
        {!!h.stale_note && <span className="text-[#8a6d00]">{str(h.stale_note)}</span>}
        {!!h.compare_date && <span>비교 기준일 {str(h.compare_date)}</span>}
      </div>
      {h.has_snapshot === false && <div className="border border-line bg-warn-soft px-2 py-1" role="status">집계가 아직 없어 모든 구역이 비어 있습니다.</div>}

      <Section title="조기 경보">
        <WarningStrip rows={c.rows("a_warn")} emptyText={str(h.warn_empty_text)} more={numOf(h.warn_more)} onMore={() => c.go(dr("warn_more"))}
          onRow={(r) => c.go(projectTarget(r))} canRow={(r) => c.can(projectTarget(r))} />
      </Section>

      <div className="flex flex-wrap gap-2" aria-label="프로젝트 상태와 제조 카드">
        {card("st_running", "진행중", "st_running", "st_running_text", "st_running_delta", "neutral").el}
        {card("st_delay", "지연", "st_delay", "st_delay_text", "st_delay_delta", "up-bad",
          urgent ? { label: `납기 긴급 ${urgentN}건`, onClick: () => c.go(urgent), disabled: !c.can(urgent) } : undefined).el}
        {card("st_ready", "시작전", "st_ready", "st_ready_text", "st_ready_delta", "neutral").el}
        {card("st_closed", "종료(올해)", "st_closed", "st_closed_text", "st_closed_delta", "up-good").el}
        {card("gr_wait", "GR 대기", "gr_wait", "gr_week_text", null, "neutral").el}
        {card("issue_open", "미결 이슈", "issue_open", "issue_urgent_text", null, "neutral",
          issueUrgent ? { label: `긴급 High ${numOf(h.issue_urgent)}건`, onClick: () => c.go(issueUrgent), disabled: !c.can(issueUrgent) } : undefined).el}
        <StatCard label="납기 준수율" value={pctText(h.otd_rate)} sub={str(h.otd_text)} onClick={() => c.go(otd)} disabled={!c.can(otd)} />
      </div>

      <Grid cols={2}><MonthSection c={c} /><DonutSection c={c} /></Grid>
      <Grid cols={2}><RiskSection c={c} /><GateSection c={c} /></Grid>
      <Grid cols={3}><GrSection c={c} /><OtdSection c={c} /><DeptIssueSection c={c} /></Grid>
      <ProjectsSection c={c} />
    </div>
  );
}

/** 구역 D */
function MonthSection({ c }: { c: Ctx }) {
  const [tab, setTab] = useState("state");
  const byMonth = c.rows("d_month");
  const typed = c.rows("d_month_type");
  const types = [...new Set(typed.map((r) => str(r.type_name)))];
  const typeSeries: BarSeries[] = types.map((t, i) => ({ key: t, label: t, color: colorOf(`t${t}`, i) }));
  const stateRows: BarRow[] = byMonth.map((r) => ({ key: str(r.ym), label: str(r.ym_text).slice(2), values: [r.wait, r.running, r.delay, r.done].map(numOf), line: typeof r.delay_pct === "number" ? r.delay_pct : null }));
  const months = byMonth.length ? byMonth.map((r) => ({ ym: str(r.ym), label: str(r.ym_text).slice(2) })) : [...new Map(typed.map((r) => [str(r.ym), { ym: str(r.ym), label: str(r.ym_text).slice(2) }])).values()];
  const typeRows: BarRow[] = months.map((m) => ({ key: m.ym, label: m.label, values: types.map((t) => numOf(typed.find((r) => str(r.ym) === m.ym && str(r.type_name) === t)?.cnt)) }));
  const empty = tab === "state" ? !stateRows.length : !typeRows.length;
  return (
    <Section title="월별 프로젝트" note="최근 12개월 · 막대 조각을 누르면 그 달 말 기준 목록" tabs={[{ id: "state", label: "상태별" }, { id: "type", label: "유형별" }]} tab={tab} onTab={setTab}>
      {empty ? <Empty /> : tab === "state" ? (
        <>
          <VBars rows={stateRows} series={STATE_SERIES} lineLabel="지연 %" label="월별 프로젝트 상태별"
            onPick={(ym, s) => c.go(monthSegmentTarget(c.drill, ym, s))} canPick={(ym, s) => c.can(monthSegmentTarget(c.drill, ym, s))} />
          <Legend series={STATE_SERIES} extra={[{ label: "지연 %", color: "#1f2328" }]} />
        </>
      ) : (
        <>
          <VBars rows={typeRows} series={typeSeries} label="월별 프로젝트 유형별" />
          <Legend series={typeSeries} />
        </>
      )}
    </Section>
  );
}

/** 구역 E */
function DonutSection({ c }: { c: Ctx }) {
  const [tab, setTab] = useState("state");
  const items = c.rows("e_donut").map((r) => ({ key: str(r.key), label: str(r.label), cnt: numOf(r.cnt) }));
  const typed = c.rows("e_donut_type");
  const typedRows: BarRow[] = typed.map((r) => ({ key: str(r.type_seq ?? r.type_name), label: str(r.type_name), values: [r.wait, r.running, r.delay, r.done, r.hold].map(numOf) }));
  const series: BarSeries[] = [...STATE_SERIES.slice(0, 3), { key: "done", label: "완료", color: STATUS_COLOR.done! }, { key: "hold", label: "홀드", color: STATUS_COLOR.hold! }];
  const h = c.head;
  return (
    <Section title="전체 프로젝트 상태" note={h.donut_date ? `기준일 ${str(h.donut_date)}` : undefined} tabs={[{ id: "state", label: "상태별" }, { id: "type", label: "유형별" }]} tab={tab} onTab={setTab}>
      {!!h.donut_note && <div className="mb-1 text-[11px] text-[#8a6d00]" role="status">{str(h.donut_note)}</div>}
      {tab === "state" ? (
        items.length ? (
          <>
            <Donut items={items} center={`총 ${numOf(h.donut_total)}건`} label="전체 프로젝트 상태" onPick={(i) => c.go(donutSliceTarget(c.drill, i.key))} canPick={(i) => c.can(donutSliceTarget(c.drill, i.key))} />
            <div className="mt-1 text-[11px] text-ink-2">조각을 누르면 프로젝트 목록(02-01)이 열립니다. 목록은 실시간이라 숫자가 다를 수 있습니다. 홀드는 목록으로 열지 않습니다.</div>
          </>
        ) : <Empty />
      ) : typedRows.length ? (<><HBars rows={typedRows} series={series} label="유형별 프로젝트 상태" /><Legend series={series} /></>) : <Empty />}
    </Section>
  );
}

/** 구역 F */
function RiskSection({ c }: { c: Ctx }) {
  const h = c.head;
  const list = c.rows("f_risk");
  const cols: TableCol[] = [
    { key: "score", label: "위험도", num: true, w: 54 }, { key: "title", label: "리스크" }, { key: "pjt_name", label: "프로젝트" }, { key: "due_date", label: "대응 기한", type: "date" },
  ];
  return (
    <Section title="전사 리스크" note="해결된 것은 뺀 건수" right={<span className="flex gap-1"><Badge tone="red">주의 필요 {numOf(h.risk_attn)}</Badge><Badge tone="blue">관리중 {numOf(h.risk_managing)}</Badge><Badge tone="gray">이슈 전환 {numOf(h.risk_to_issue)}</Badge></span>}>
      <div className="flex flex-wrap items-start gap-4">
        <RiskMatrix rows={c.rows("f_matrix")} />
        <div className="min-w-[240px] flex-1">
          <div className="mb-0.5 font-semibold">주의 필요 리스크</div>
          <SimpleTable cols={cols} rows={list} label="주의 필요 리스크" onRow={(r) => c.go(riskRowTarget(r))} canRow={(r) => c.can(riskRowTarget(r))} empty="주의 필요한 리스크가 없습니다" />
        </div>
      </div>
    </Section>
  );
}

/** 구역 G */
function GateSection({ c }: { c: Ctx }) {
  const counts = c.rows("g_gate");
  const cols: TableCol[] = [
    { key: "gate_label", label: "게이트" }, { key: "pjt_name", label: "프로젝트" }, { key: "status_name", label: "상태" }, { key: "plan_to", label: "날짜", type: "date" },
    { key: "delay_days", label: "지연(일)", num: true, type: "int", render: (r) => (numOf(r.delay_days) > 0 ? <span className="text-danger">{numOf(r.delay_days)}</span> : "") },
  ];
  return (
    <Section title="게이트 리뷰 현황" right={numOf(c.head.gate_delay) > 0 ? <Badge tone="red">지연 {numOf(c.head.gate_delay)}</Badge> : undefined}>
      {counts.length ? (
        <div className="mb-1.5 flex flex-wrap gap-1.5">{counts.map((g) => <span key={str(g.name)} className="border border-line px-1.5 py-0.5">{str(g.name)} <b>{numOf(g.count)}</b></span>)}</div>
      ) : <Empty />}
      <div className="mb-0.5 font-semibold">심사 임박·지연</div>
      <SimpleTable cols={cols} rows={c.rows("g_list")} label="심사 임박·지연" onRow={(r) => c.go(gateRowTarget(r))} canRow={(r) => c.can(gateRowTarget(r))} empty="임박·지연된 심사가 없습니다" />
    </Section>
  );
}

/** 구역 H */
function GrSection({ c }: { c: Ctx }) {
  const rows: BarRow[] = c.rows("h_gr").map((r) => ({ key: str(r.gate_code), label: str(r.gate_code), values: [numOf(r.normal), numOf(r.delay)] }));
  const series: BarSeries[] = [{ key: "normal", label: "정상", color: STATUS_COLOR.running! }, { key: "delay", label: "지연", color: STATUS_COLOR.delay! }];
  const check = c.rows("h_check").map((r) => ({ key: str(r.key), label: str(r.label), cnt: numOf(r.cnt) }));
  return (
    <Section title="GR 단계별 현황" note="지금 그 게이트로 가는 프로젝트 수(표시만)">
      {rows.length ? (<><HBars rows={rows} series={series} label="GR 단계별 프로젝트" /><Legend series={series} /></>) : <Empty />}
      <div className="mt-2 font-semibold">GR Pass / Fail</div>
      {check.length ? <Donut items={check} center="점검" size={104} label="GR 점검 결과" /> : <Empty />}
    </Section>
  );
}

/** 구역 I */
function OtdSection({ c }: { c: Ctx }) {
  const rows = c.rows("i_otd");
  const target = rows.length && typeof rows[0]!.target === "number" ? (rows[0]!.target as number) : null;
  const points = rows.map((r) => ({ label: str(r.ym_text).slice(2), value: typeof r.rate === "number" ? r.rate : null }));
  return (
    <Section title="납기 준수율" note="점을 누르면 그 달 납기 준수율 관리">
      {rows.length ? <LineChart points={points} target={target} label="월별 납기 준수율" onPick={(i) => c.go(otdPointTarget(rows[i]!.ym))} canPick={(i) => c.can(otdPointTarget(rows[i]!.ym))} /> : <Empty />}
    </Section>
  );
}

/** 구역 J */
function DeptIssueSection({ c }: { c: Ctx }) {
  const rows: BarRow[] = c.rows("j_dept_issue").map((r) => ({ key: str(r.dept_seq ?? r.dept_name), label: str(r.dept_name), values: [numOf(r.urgent), numOf(r.other)] }));
  const series: BarSeries[] = [{ key: "urgent", label: "긴급", color: STATUS_COLOR.delay! }, { key: "other", label: "그 밖", color: STATUS_COLOR.wait! }];
  const t = drillTarget(c.drill, "issue_open");
  return (
    <Section title="부서별 이슈 현황" note="조치자 부서 · 누르면 미결 이슈 목록(부서 조건은 없음)">
      {rows.length ? (<><HBars rows={rows} series={series} label="부서별 미결 이슈" onPick={() => c.go(t)} canPick={() => c.can(t)} /><Legend series={series} /></>) : <Empty />}
    </Section>
  );
}

/** 구역 K */
function ProjectsSection({ c }: { c: Ctx }) {
  const h = c.head;
  const cols: TableCol[] = [
    { key: "pjt_name", label: "프로젝트명", render: (r) => <div><div className="font-semibold">{str(r.pjt_name)}</div><div className="text-[11px] text-ink-2">{str(r.pjt_no)}</div></div> },
    { key: "dept_name", label: "부서" }, { key: "pm_name", label: "PM" },
    { key: "cust_name", label: "구분", render: (r) => <span>{str(r.cust_name)} {r.overseas === true && <Badge tone="blue">해외 발주처</Badge>}</span> },
    { key: "stage_name", label: "현재 단계" }, { key: "gr_text", label: "GR 단계" },
    { key: "plan_from", label: "시작일", type: "date" }, { key: "plan_to", label: "종료일", type: "date" }, { key: "due_text", label: "납기일" },
    { key: "status", label: "상태", render: (r) => <Badge tone={STATUS_TONE[str(r.status)] ?? "gray"}>{str(r.status)}</Badge> },
    { key: "plan_rate", label: "진척", num: true, render: (r) => <div><div className="text-[11px] text-ink-2">{pctText(r.plan_rate)}</div><div style={{ color: r.act_red === true ? "#b3261e" : undefined, fontWeight: 600 }}>{pctText(r.act_rate)}</div></div> },
    { key: "module_text", label: "모듈", num: true },
    { key: "act_mh", label: "공수(MH)", num: true, render: (r) => <span title={r.plan_mh != null ? `계획 ${cardText(r.plan_mh)} MH` : "제작 공수"}>{typeof r.act_mh === "number" ? r.act_mh.toLocaleString("ko-KR", { maximumFractionDigits: 1 }) : ""}{r.mh_prov === true ? " 잠정" : ""}</span> },
    { key: "issue_cnt", label: "이슈", num: true, type: "int" }, { key: "ncr_cnt", label: "NCR", num: true, type: "int" },
  ];
  const more = drillTarget(c.drill, "more");
  return (
    <Section title="전체 프로젝트 현황" note={h.k_total != null ? `전체 ${numOf(h.k_total)}건 중 10줄 · 행을 누르면 프로젝트 대시보드` : undefined}
      right={<button className="btn" disabled={!c.can(more)} onClick={() => c.go(more)}>More</button>}>
      <SimpleTable cols={cols} rows={c.rows("k_projects")} label="전체 프로젝트 현황" onRow={(r) => c.go(projectTarget(r))} canRow={(r) => c.can(projectTarget(r))} empty="프로젝트가 없습니다" />
    </Section>
  );
}

// ================================================================ 06-02 프로젝트 대시보드

function Project({ c, baseline, onBaseline }: { c: Ctx; baseline: string; onBaseline: (bl: string) => void }) {
  const h = c.head;
  const pjt = h.pjt_seq;
  const [issueTab, setIssueTab] = useState("status");
  const tasks = c.rows("c_task").map((r) => ({ key: str(r.key), label: str(r.label), cnt: numOf(r.cnt) }));
  const issues = c.rows(issueTab === "status" ? "d_issue_status" : "d_issue_type").map((r) => ({ key: str(r.code_cd), label: str(r.label), cnt: numOf(r.cnt) }));
  const keyCols = columnsOf(c.sheetCols("b_key"), ["task_name", "status", "task_flag", "assignee", "plan_from", "plan_to", "act_days", "done_rate"]);
  const unitCols: TableCol[] = [
    { key: "unit_name", label: "호기" }, { key: "due_date", label: "납품예정일", type: "date" }, { key: "exp_ship_date", label: "예상 출하일", type: "date" },
    { key: "float_days", label: "여유(일)", num: true, render: (r) => (r.float_days == null ? "" : <span style={{ color: numOf(r.float_days) < 0 ? "#b3261e" : undefined }}>{numOf(r.float_days)}</span>) },
    { key: "judge", label: "납기 판정", render: (r) => (r.judge ? <Badge tone={JUDGE_TONE[str(r.judge)] ?? "gray"}>{str(r.judge)}</Badge> : "") },
    { key: "d_text", label: "D-n" }, { key: "deliv_date", label: "납품일", type: "date" }, { key: "ncr_cnt", label: "미결 NCR", num: true, type: "int" },
  ];
  const baselines = c.rows("f_baselines");
  const markers = c.rows("f_markers").map((m) => ({ date: str(m.date), bl_no: str(m.bl_no), bl_name: str(m.bl_name), reason_text: m.reason_text as string | null }));
  const cost = c.rows("i_cost")[0];
  const costTarget = drillTarget(c.drill, "cost");
  const scurve = scurveTarget(c.drill, pjt);
  const amount = (v: unknown) => cardText(typeof v === "number" ? Math.round(v) : v);
  return (
    <div className="flex flex-col gap-2">
      <div className="panel flex flex-wrap items-center gap-x-4 gap-y-1 px-3 py-2" aria-label="프로젝트 머리">
        <span className="text-[15px] font-semibold">{str(h.pjt_name)}</span>
        <span className="text-ink-2">{str(h.pjt_no)}</span>
        {!!h.status && <Badge tone={STATUS_TONE[str(h.status)] ?? "gray"}>{str(h.status)}</Badge>}
        {!!h.sec_grade && <Badge tone="orange" title="보안 등급">{str(h.sec_grade)}</Badge>}
        <span>매출처 {str(h.cust_name) || "-"}</span><span>PM {str(h.pm_name) || "-"}</span><span>PMO {str(h.pmo_name) || "-"}</span>
        <span>계획 {str(h.plan_from)} ~ {str(h.plan_to)}</span>
        <span>진척 <span className="text-ink-2">{pctText(h.plan_rate)}</span> / <b style={{ color: h.act_red === true ? "#b3261e" : undefined }}>{pctText(h.act_rate)}</b></span>
        <span>현재 STAGE {str(h.stage_name) || "-"}</span>
        <span>실적공수 {cardText(h.act_mh)} MH{h.mh_prov === true ? " (잠정 포함)" : ""}</span>
        {!!h.base_text && <span className="text-ink-2">{str(h.base_text)}</span>}
      </div>

      <Section title="STAGE 흐름"><StageCards rows={c.rows("a_stage")} /></Section>
      <Section title={`${str(h.key_stage_name) ? `(${str(h.key_stage_name)}) ` : ""}STAGE 주요, KEY TASK 현황`}>
        <SimpleTable cols={keyCols} rows={c.rows("b_key")} label="주요·KEY TASK" empty="자료 없음" />
      </Section>

      <Grid cols={2}>
        <Section title="프로젝트 상태" note="말단 작업 · 조각을 누르면 그 상태의 작업 목록">
          {tasks.length ? <Donut items={tasks} center={`작업 ${numOf(h.task_total)}`} label="작업 상태" onPick={(i) => c.go(taskStatusTarget(c.drill, i.label))} canPick={(i) => c.can(taskStatusTarget(c.drill, i.label))} /> : <Empty />}
        </Section>
        <Section title="이슈 현황" tabs={[{ id: "status", label: "상태별" }, { id: "type", label: "구분별" }]} tab={issueTab} onTab={setIssueTab}>
          {issues.length ? <Donut items={issues} center="이슈" label="이슈 현황" onPick={(i) => c.go(issueSliceTarget(pjt, i.key, issueTab === "status" ? "status" : "type"))}
            canPick={(i) => c.can(issueSliceTarget(pjt, i.key, issueTab === "status" ? "status" : "type"))} /> : <Empty />}
        </Section>
      </Grid>

      <Section title="작업배정 현황" note={h.assign_from ? `${str(h.assign_from)} ~ ${str(h.assign_to)}(이번 달과 다음 달) · 작업 막대를 누르면 작업 상세` : undefined}>
        <AssignMini rows={c.rows("e_assign") as AssignRow[]} from={str(h.assign_from) || null} to={str(h.assign_to) || null} today={str(h.today) || null}
          onPickTask={(r) => c.go(taskDetailTarget(r))} />
      </Section>

      <Section title="S-Curve" note={`기준선 ${baseline || "-"}`}
        right={baselines.length > 1 ? (
          <label className="flex items-center gap-1"><span className="text-ink-2">기준선</span>
            <select className="inp" style={{ width: 170, height: 22 }} value={baseline} onChange={(e) => onBaseline(e.target.value)} aria-label="기준선 선택">
              {baselines.map((b) => <option key={str(b.bl_no)} value={str(b.bl_no)}>{str(b.bl_no)} {str(b.bl_name)}</option>)}
            </select>
          </label>
        ) : undefined}>
        <SCurve points={c.rows("f_points").map((p) => ({ date: str(p.date), plan: nn(p.plan), actual: nn(p.actual), forecast: nn(p.forecast) }))} markers={markers}
          today={str(h.today) || null} summary={str(h.scurve_text) || null} forecastEnd={str(h.forecast_end) || null}
          onPickDot={() => c.go(scurve)} canPick={c.can(scurve)} />
        {h.gap_pp == null && !!c.rows("f_points").length && <div className="mt-1 text-[11px] text-ink-2">오늘 기준 계획·실적 값이 없어 차이 문구를 만들지 못했습니다.</div>}
      </Section>

      <Section title="호기별 납기" note="행을 누르면 호기 상세">
        <SimpleTable cols={unitCols} rows={c.rows("g_unit")} label="호기별 납기" onRow={(r) => c.go(unitTarget(r))} canRow={(r) => c.can(unitTarget(r))} empty="호기가 없습니다" />
      </Section>

      <Section title={`조기 경보${h.warn_total != null ? ` (${numOf(h.warn_total)}건)` : ""}`} note="발생중 + 최근 30일 해소">
        <WarningStrip rows={c.rows("h_warn")} showStatus />
      </Section>

      <Section title="비용 요약" note="누르면 비용현황" right={<button className="btn" disabled={!c.can(costTarget)} onClick={() => c.go(costTarget)}>비용현황</button>}>
        {h.cost_visible === false || !cost ? <Empty text="비용 요약을 볼 수 없습니다(권한 또는 자료 없음)" /> : (
          <div className="flex flex-wrap gap-2">
            <StatCard label="총 예산" value={amount(cost.budget_total)} />
            <StatCard label="품의 누계" value={amount(cost.appro_cum)} sub={`집행률 ${pctText(cost.appro_rate)}`} />
            <StatCard label="원가 누계" value={amount(cost.cost_cum)} sub={`집행률 ${pctText(cost.cost_rate)}`} />
            <StatCard label="잔액" value={amount(cost.balance)} sub={`${cost.has_provisional === true ? "잠정 포함 · " : ""}마지막 확정 ${cellYm(cost.last_confirmed_ym)}`} />
            <StatCard label="잔액 10% 미만" value={cost.low_bal_cnt} sub="예산과목" />
            <StatCard label="예산 초과" value={cost.over_budget_cnt} sub="예산과목" />
          </div>
        )}
      </Section>
    </div>
  );
}

const nn = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const cellYm = (v: unknown) => (typeof v === "string" && /^\d{6}$/.test(v) ? `${v.slice(0, 4)}-${v.slice(4)}` : str(v) || "-");

// ================================================================ 06-03 개인 대시보드

const PERSONAL_CARDS: { key: string; label: string; head: string }[] = [
  { key: "my_task", label: "내 작업", head: "my_task" }, { key: "my_issue", label: "이슈", head: "my_issue" }, { key: "my_req", label: "승인요청", head: "my_req" },
  { key: "my_gate", label: "게이트리뷰 승인요청", head: "my_gate" }, { key: "my_deliv", label: "산출물", head: "my_deliv" }, { key: "my_project", label: "프로젝트", head: "my_project" },
];

function Personal({ c }: { c: Ctx }) {
  const h = c.head;
  const [issueTab, setIssueTab] = useState("status");
  const [week, setWeek] = useState("this");
  const tasks = c.rows("task_donut").map((r) => ({ key: str(r.key), label: str(r.label), cnt: numOf(r.cnt) }));
  const issues = c.rows(issueTab === "status" ? "issue_status" : "issue_type").map((r) => ({ key: str(r.code_cd), label: str(r.label), cnt: numOf(r.cnt) }));
  const plan = c.rows("plan_tasks").filter((r) => str(r.week) === week);
  const planCols: TableCol[] = [
    { key: "pjt_name", label: "프로젝트명" }, { key: "task_name", label: "작업명" }, { key: "approver_name", label: "승인자" },
    { key: "plan_from", label: "시작일", type: "date" }, { key: "plan_to", label: "완료일", type: "date" }, { key: "rate", label: "완료율", num: true, render: (r) => `${numOf(r.rate)}%` },
  ];
  const delayCols: TableCol[] = [
    { key: "pjt_name", label: "프로젝트명" }, { key: "task_name", label: "작업명" }, { key: "plan_to", label: "계획완료", type: "date" }, { key: "delay_type", label: "지연 구분" },
    { key: "delay_days", label: "지연 일수", num: true, type: "int" },
    { key: "overrun_text", label: "Over-run", render: (r) => {
      const t = overrunTarget(c.drill, r);
      if (r.can_overrun === true) return <button className="btn" style={{ height: 20 }} disabled={!c.can(t)} onClick={(e) => { e.stopPropagation(); c.go(t); }}>Over-run 등록</button>;
      return <span>{r.has_overrun === true ? str(r.overrun_text) || "등록됨" : ""}</span>;
    } },
  ];
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2" aria-label="내 카드">
        {PERSONAL_CARDS.map((p) => {
          const t = drillTarget(c.drill, p.key);
          return <StatCard key={p.key} label={p.label} value={h[p.head]} sub="View More" onClick={() => c.go(t)} disabled={!c.can(t)} />;
        })}
      </div>
      <Grid cols={2}>
        <Section title="작업 진행상태">{tasks.length ? <Donut items={tasks} center="내 작업" label="작업 진행상태" /> : <Empty />}</Section>
        <Section title="이슈 현황" tabs={[{ id: "status", label: "상태별" }, { id: "type", label: "구분별" }]} tab={issueTab} onTab={setIssueTab} note="내가 조치자인 이슈 전체">
          {issues.length ? <Donut items={issues} center="이슈" label="이슈 현황" /> : <Empty />}
        </Section>
      </Grid>
      <Section title="예정작업" tabs={[{ id: "this", label: "금주" }, { id: "next", label: "차주" }]} tab={week} onTab={setWeek} note="행을 누르면 내 작업(그 프로젝트)">
        <SimpleTable cols={planCols} rows={plan} label="예정작업" onRow={(r) => c.go(planTaskTarget(r))} canRow={(r) => c.can(planTaskTarget(r))} empty="예정된 작업이 없습니다" />
      </Section>
      <Section title="내 지연 작업" note="Over-run 등록은 내 작업 화면에서 그 프로젝트를 골라 합니다">
        <SimpleTable cols={delayCols} rows={c.rows("my_delay")} label="내 지연 작업" empty="지연된 작업이 없습니다" />
      </Section>
    </div>
  );
}
