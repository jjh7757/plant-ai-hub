// 06-02 구역 A: STAGE 흐름 카드(02의 STAGE 카드 자료). 단계명 · 진도율 막대 · 날짜 · 게이트 배지.
import type { Json } from "@plant/ui";
import { cellText } from "../../logic/dash";
import { Badge, Empty } from "./Section";

const d = (v: unknown) => cellText("date", v);
const GATE_TONE: Record<string, "green" | "blue" | "orange" | "red" | "gray"> = { 통과: "green", 조건부: "orange", 진행: "blue", 반려: "red", 대기: "gray", 스킵: "gray" };

export function StageCards({ rows }: { rows: Json[] }) {
  if (!rows.length) return <Empty />;
  return (
    <div className="flex gap-1.5 overflow-x-auto pb-1" role="list" aria-label="STAGE 흐름">
      {rows.map((c, i) => {
        const cur = c.is_current === true;
        const rate = typeof c.done_rate === "number" ? Math.min(100, Math.max(0, c.done_rate)) : 0;
        const phase = String(c.phase ?? "");
        const late = typeof c.late_days === "number" && c.late_days > 0 ? c.late_days : 0;
        return (
          <div key={String(c.stage_seq ?? i)} role="listitem" className="flex min-w-[132px] flex-1 flex-col gap-0.5 border px-2 py-1.5" style={{ borderColor: cur ? "#2c5f8e" : "#cfd3d8", background: cur ? "#e6eef6" : "#fff" }}>
            <div className="flex items-center gap-1">
              <span className="text-[11px] text-ink-2">STAGE {String(c.stage_order ?? i + 1)}</span>
              {cur && <Badge tone="blue">진행중</Badge>}
              {!cur && phase === "완료" && <Badge tone="green">완료</Badge>}
            </div>
            <div className="font-semibold">{String(c.stage_name ?? "")}</div>
            <div className="h-1.5 bg-line-soft" title={`진도율 ${rate}%`}><div className="h-full" style={{ width: `${rate}%`, background: phase === "완료" ? "#2e7d4f" : "#2c6fbb" }} /></div>
            <div className="text-[11px] text-ink-2">진도율 {Math.round(rate)}%</div>
            <div className="text-[11px]">
              {phase === "완료" && c.done_date != null && <div>완료일 {d(c.done_date)}</div>}
              {phase !== "완료" && c.plan_to != null && cur && <div>계획일 {d(c.plan_to)}</div>}
              {phase !== "완료" && c.fc_to != null && <div style={{ color: late ? "#b3261e" : undefined }}>예상일 {d(c.fc_to)}{late ? ` (+${late}일)` : ""}</div>}
            </div>
            {c.gate_code != null && c.gate_code !== "" && <div><Badge tone={GATE_TONE[String(c.gate_status ?? "")] ?? "gray"} title="게이트 상태">{String(c.gate_code)} {String(c.gate_status ?? "")}</Badge></div>}
          </div>
        );
      })}
    </div>
  );
}
