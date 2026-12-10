// 조기 경보 띠: 등급 배지 · 대상 · 내용 · 납기 · 근거 · 조치 부서 · 경과, 줄을 누르면 그 프로젝트로.
import type { Json } from "@plant/ui";
import { Badge, Empty } from "./Section";

const LEVEL_TONE: Record<string, "red" | "orange" | "yellow" | "gray"> = { 상: "red", 중: "orange", 하: "yellow" };
const s = (v: unknown) => (v == null ? "" : String(v));

export function WarningStrip({ rows, emptyText, more, onMore, onRow, canRow, showStatus }: {
  rows: Json[]; emptyText?: string | null;
  /** 넘친 건수. 0보다 크면 `더보기 n건` */
  more?: number; onMore?: () => void; moreDisabled?: boolean;
  /** 줄의 `상세 분석`·줄 누르기 */
  onRow?: (row: Json) => void; canRow?: (row: Json) => boolean;
  /** 06-02 구역 H: 해소된 경보를 흐리게 보이고 해소일을 적는다 */
  showStatus?: boolean;
}) {
  if (!rows.length) return <Empty text={emptyText || "발생중인 조기 경보가 없습니다"} />;
  return (
    <div className="flex flex-col" role="list" aria-label="조기 경보">
      {rows.map((r, i) => {
        const resolved = showStatus && r.status === "해소";
        const ok = !!onRow && (canRow ? canRow(r) : true);
        return (
          <div key={String(r.ew_seq ?? i)} role="listitem" className="flex flex-wrap items-center gap-x-2 gap-y-0.5 border-b border-line-soft py-1" style={{ opacity: resolved ? 0.55 : 1 }}>
            <Badge tone={LEVEL_TONE[s(r.level)] ?? "gray"}>{s(r.level) || "-"}</Badge>
            <span className="font-semibold">{s(r.target_text)}</span>
            {/* 좁은 창에서 내용이 한 글자 폭으로 눌리지 않게 최소 폭을 두고, 모자라면 다음 줄로 넘긴다 */}
            <span style={{ flex: "1 1 18rem", minWidth: "12rem" }}>{s(r.message)}</span>
            {r.d_text != null && <span className="font-semibold" style={{ color: s(r.d_text).startsWith("D+") ? "#b3261e" : undefined }}>{s(r.d_text)}</span>}
            {r.ref_text != null && r.ref_text !== "" && <span className="text-ink-2">근거 {s(r.ref_text)}</span>}
            {r.action_dept_name != null && r.action_dept_name !== "" && <span className="text-ink-2">조치 {s(r.action_dept_name)}</span>}
            <span className="text-ink-2">{resolved ? `해소 ${s(r.resolved_date)}` : s(r.days_text)}</span>
            {onRow && <button className="btn" disabled={!ok} onClick={() => onRow(r)} title={ok ? undefined : "열 수 없는 화면입니다"}>상세 분석</button>}
          </div>
        );
      })}
      {!!more && more > 0 && <div className="pt-1"><button className="btn" onClick={onMore} disabled={!onMore}>더보기 {more}건</button></div>}
    </div>
  );
}
