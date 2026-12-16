// 조사 화면 첫 쪽의 구성 그림: 이상이 난 곳과, 들어와서 지나간 길(op/path.py). 걸린 조치는 장비의 지금 상태로 덧그린다.
import type { ActionBoard, IncidentPath, PathHop, TodoAct } from "../api";
import { NH, NW, ROW, TOP, W, boxes, height, lines, lit } from "../lib/topo";

const cut = (t: string, n: number) => (t.length > n ? t.slice(0, n - 1) + "…" : t);
/** 검사를 지나 정상으로 나간 메일. 침입 경로와 색을 달리한다. */
export const sent = (h: PathHop) => !!h.via && h.state === "통과";
const DONE = { 주소차단: "차단 중", 서버분리: "분리 중", 계정잠금: "잠금" } as const;

/** 조치가 걸린 자리와 글. 서비스는 지금 답하면 표시한다. */
function treated(p: IncidentPath, acts: TodoAct[], board: ActionBoard | null): Map<string, string> {
  const out = new Map<string, string>();
  const id = (name: string) => p.rows.flatMap((r) => r.nodes).find((n) => n.id === name || n.hosts.includes(name))?.id;
  for (const a of acts) {
    if (a.kind === "서비스재시작") {
      if (board?.device.services.some((s) => s.name === a.target && s.up)) out.set(a.target, "정상 응답");
      continue;
    }
    if (a.kind === "로그백업" || a.kind === "파일정리") continue;  // 한 번 하고 끝나는 조치라 그림에 걸어 두지 않는다
    if (!board?.device.active.some((x) => x.kind === a.kind && x.target === a.target)) continue;
    const where = a.kind === "계정잠금" ? "remote" : a.kind === "서버분리" ? id(a.name) : p.marks.find((m) => m.text === a.target)?.id;
    if (where) out.set(where, a.kind === "계정잠금" ? `${a.target} ${DONE[a.kind]}` : DONE[a.kind]);
  }
  return out;
}

export function SystemMap({ p, acts, board }: { p: IncidentPath; acts: TodoAct[]; board: ActionBoard | null }) {
  const at = boxes(p), ls = lines(p), on = lit(p), ok = treated(p, acts, board);
  const marks = new Map(p.marks.map((m) => [m.id, m]));
  const nodes = [...p.rows.flatMap((r) => r.nodes.map((n) => ({ id: n.id, name: n.name, full: n.name }))), ...p.outside.map((o) => ({ id: o.id, name: cut(o.name, 17), full: o.name }))];
  return (
    <svg className="topo" viewBox={`0 0 ${W} ${height(p)}`} role="img" aria-label={`시스템 구성 그림. ${p.hops.map((h, i) => `${i + 1}. ${h.text}`).join(" ")}`}>
      <defs>{["bad", "sent"].map((k) => (
        <marker key={k} id={`topo-${k}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L8 4 L0 8 Z" className={`topo-head ${k}`} /></marker>
      ))}</defs>
      {p.rows.map((r, i) => (
        <g key={r.name}>
          {i > 0 && <line x1="0" x2={W} y1={TOP + i * ROW - 14} y2={TOP + i * ROW - 14} className="topo-rule" />}
          <text x={W} y={TOP + i * ROW} className="topo-zone">{r.name}</text>
        </g>
      ))}
      {ls.map((l) => l.fan && <path key={l.n} d={l.d} className="topo-line fan" />)}
      {ls.map((l) => !l.fan && l.d && (
        <g key={l.n}>
          {l.faint && <path d={l.faint} className="topo-line rest" />}
          <path d={l.d} className={`topo-line ${l.hop.state === "추정" ? "guess" : sent(l.hop) ? "sent" : ""}`} markerEnd={l.arrow ? `url(#topo-${sent(l.hop) ? "sent" : "bad"})` : undefined} />
        </g>
      ))}
      {nodes.map((n) => {
        const b = at.get(n.id)!, m = marks.get(n.id), done = ok.get(n.id), sub = done ?? m?.text;
        const cls = done ? "ok" : m?.level === "이상" ? "bad" : m ? "warn" : on.has(n.id) ? "on" : "dim";
        return (
          <g key={n.id} className={`topo-node ${cls}`} transform={`translate(${b.x} ${b.y})`}>
            <title>{n.full}{sub ? `: ${sub}` : ""}</title>
            <rect width={NW} height={NH} rx="4" />
            <text x={NW / 2} y={sub ? 16 : 23} className={n.name.length > 11 ? "small" : ""}>{n.name}</text>
            {sub && <text x={NW / 2} y="30" className="sub">{cut(sub, 14)}</text>}
          </g>
        );
      })}
      {ls.flatMap((l) => l.cross.map(([x, y], i) => <path key={`${l.n}-${i}`} d={`M${x - 4} ${y - 4} l8 8 m0 -8 l-8 8`} className="topo-cross" />))}
      {ls.map((l) => (
        <g key={l.n} transform={`translate(${l.tag[0]} ${l.tag[1]})`} className={`topo-tag ${sent(l.hop) ? "sent" : ""}`}><circle r="8.5" /><text y="3.8">{l.n}</text></g>
      ))}
    </svg>
  );
}
