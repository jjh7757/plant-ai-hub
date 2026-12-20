// 모니터링의 시스템 구성 그림(AI 30): 조사 화면과 같은 자리·크기(lib/topo.ts)에 상자 색만 칠한다. 선은 그리지 않는다.
import type { MonitorMap } from "../api";
import { boxColor, boxView, plain } from "../lib/sysmap";
import { NH, NW, ROW, TOP, W, boxes, height } from "../lib/topo";

const cut = (t: string, n: number) => (t.length > n ? t.slice(0, n - 1) + "…" : t);

export function ConfigMap({ m, pick, onPick }: { m: MonitorMap; pick: string | null; onPick: (id: string) => void }) {
  const p = plain(m), at = boxes(p);
  const all = p.rows.flatMap((r) => r.nodes);
  return (
    <svg className="topo" viewBox={`0 0 ${W} ${height(p)}`} role="group" aria-label="시스템 구성. 상자를 고르면 이어진 점검을 보여 줍니다.">
      {p.rows.map((r, i) => (
        <g key={r.name}>
          {i > 0 && <line x1="0" x2={W} y1={TOP + i * ROW - 14} y2={TOP + i * ROW - 14} className="topo-rule" />}
          <text x={W} y={TOP + i * ROW} className="topo-zone">{r.name}</text>
        </g>
      ))}
      {all.map((n) => {
        const b = at.get(n.id)!, v = boxView(m, n.id), c = boxColor(v.state), none = v.state === "점검 없음";
        return (
          <g key={n.id} className={`topo-node topo-pick ${none ? "dim" : ""} ${pick === n.id ? "sel" : ""}`} transform={`translate(${b.x} ${b.y})`}
            role="button" tabIndex={0} aria-pressed={pick === n.id} aria-label={`${n.name}: ${v.state}. ${v.note}`}
            onClick={() => onPick(n.id)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(n.id); } }}>
            <title>{n.name}: {v.state}</title>
            <rect width={NW} height={NH} rx="4" style={none ? undefined : { stroke: c, fill: `${c}26`, strokeDasharray: v.state === "수집 끊김" ? "4 3" : undefined }} />
            <text x={NW / 2} y="16" className={n.name.length > 11 ? "small" : ""}>{n.name}</text>
            <text x={NW / 2} y="30" className="sub" style={none ? undefined : { fill: c }}>{cut(v.note, 14)}</text>
          </g>
        );
      })}
    </svg>
  );
}
