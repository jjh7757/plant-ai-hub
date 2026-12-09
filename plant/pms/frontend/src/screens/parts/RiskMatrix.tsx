// 3×3 리스크 매트릭스: 세로 발생가능성(위가 높음), 가로 영향정도. 칸 색은 위험도 단계, 칸 안은 건수.
import { matrixGrid, RISK_COLOR } from "../../logic/charts";

export function RiskMatrix({ rows, onPick, canPick }: {
  rows: { prob?: unknown; impact?: unknown; count?: unknown }[];
  /** 칸을 눌렀을 때. 1차에는 누를 곳이 없어 비워 둔다 */
  onPick?: (prob: number, impact: number) => void; canPick?: boolean;
}) {
  const grid = matrixGrid(rows);
  const ok = !!onPick && canPick !== false;
  const LV = ["", "하", "중", "상"];
  return (
    <div className="inline-grid items-stretch gap-0.5" style={{ gridTemplateColumns: "34px repeat(3, 56px)" }} role="table" aria-label="리스크 매트릭스">
      {grid.map((line) => [
        <div key={`h${line[0]!.prob}`} className="flex items-center justify-end pr-1 text-[11px] text-ink-2" role="rowheader">{LV[line[0]!.prob]}</div>,
        ...line.map((c) => {
          const cls = "flex h-10 items-center justify-center border border-line text-[15px] font-semibold";
          const style = { background: RISK_COLOR[c.grade], opacity: c.count ? 1 : 0.7 };
          const title = `발생 ${LV[c.prob]} × 영향 ${LV[c.impact]} (위험도 ${c.score}, ${c.grade}) ${c.count}건`;
          return ok
            ? <button key={`${c.prob}.${c.impact}`} className={cls} style={style} title={title} onClick={() => onPick!(c.prob, c.impact)}>{c.count}</button>
            : <div key={`${c.prob}.${c.impact}`} className={cls} style={style} title={title} role="cell">{c.count}</div>;
        }),
      ])}
      <div />
      {[1, 2, 3].map((i) => <div key={i} className="text-center text-[11px] text-ink-2">{LV[i]}</div>)}
      <div className="col-span-4 flex justify-between pl-[34px] text-[10px] text-ink-2"><span>세로 발생가능성</span><span>가로 영향정도</span></div>
    </div>
  );
}
