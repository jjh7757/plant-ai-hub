// 구성 그림의 자리와 선(AI 02 9.8절). 허브가 준 줄 순서대로 위에서 아래로 놓고, 맨 오른쪽 칸은 메일이 나가는 길로 비워 둔다.
import type { IncidentPath, PathHop } from "../api";

export const W = 540, NW = 90, NH = 38, COL = 102, ROW = 66, TOP = 12;
export interface Box { x: number; y: number; row: number }
export interface Line { n: number; hop: PathHop; d: string; faint?: string; cross: [number, number][]; tag: [number, number]; arrow: boolean; fan: boolean }

const colX = (i: number) => 6 + i * COL;
export const height = (p: IncidentPath) => TOP + p.rows.length * ROW - 20;

export function boxes(p: IncidentPath): Map<string, Box> {
  const out = new Map<string, Box>();
  p.rows.forEach((r, row) => r.nodes.forEach((n, i) => {
    // 회사 밖 메일이 오른쪽 두 칸을 쓴다. 협력사 메일은 그 왼쪽에 둔다
    out.set(n.id, { x: colX(i), y: TOP + row * ROW, row });
  }));
  p.outside.forEach((o, i) => out.set(o.id, { x: colX(4 - i), y: TOP, row: 0 }));
  return out;
}

/** 상자 가운데서 상대 쪽으로 나가다 상자 테두리와 만나는 점. */
function edge(b: Box, to: Box): [number, number] {
  const cx = b.x + NW / 2, cy = b.y + NH / 2, dx = to.x - b.x, dy = to.y - b.y;
  const k = Math.min(dx ? (NW / 2 + 5) / Math.abs(dx) : Infinity, dy ? (NH / 2 + 5) / Math.abs(dy) : Infinity);
  return [cx + dx * k, cy + dy * k];
}

/** 선분이 상자 안을 지나는가(양 끝은 바깥 테두리에서 시작하므로 끝점은 따지지 않는다). */
function crosses(p: [number, number], q: [number, number], b: Box): boolean {
  for (let t = 0.02; t < 0.99; t += 0.02) {
    const x = p[0] + (q[0] - p[0]) * t, y = p[1] + (q[1] - p[1]) * t;
    if (x > b.x - 3 && x < b.x + NW + 3 && y > b.y - 3 && y < b.y + NH + 3) return true;
  }
  return false;
}

export function lines(p: IncidentPath): Line[] {
  const at = boxes(p);
  let mails = 0;
  return p.hops.map((hop, i) => {
    const n = i + 1, a = at.get(hop.from)!, mid = a.x + NW / 2, base = { n, hop, cross: [] as [number, number][], arrow: false, fan: false };
    // 탐색한 곳 가운데 이미 길이 그려진 상대는 뺀다(선이 겹친다). 글에는 그대로 센다
    const drawn = (id: string) => hop.to.length > 1 && p.hops.some((h) => h !== hop && h.to.length === 1 && ((h.from === id && h.to[0] === hop.from) || (h.from === hop.from && h.to[0] === id)));
    const to = hop.to.filter((id) => !drawn(id)).flatMap((id) => at.get(id) ?? []);
    const alone: Line = { ...base, d: "", tag: [a.x, a.y] };
    if (to.length === 0) return alone;
    const via = hop.via ? at.get(hop.via) : undefined;
    if (via) {  // 보낸 컴퓨터 → 아래 틈 → 메일 발송 서버 → 오른쪽 빈 칸을 따라 회사 밖
      const k = mails++, gap = a.y + NH + 10 + k * 8, inX = via.x + 14 + k * 11, outX = via.x + 56 - k * 13, dst = to[0]!, dx = dst.x + NW / 2;
      const up = dx > via.x ? `M${outX} ${via.y} V${dst.y + NH + 3}` : `M${outX} ${via.y} V${dst.y + NH + 16} H${dx} V${dst.y + NH + 3}`;
      const into = `M${mid + k * 10} ${a.y + NH} V${gap} H${inX} V${via.y}`, tag: [number, number] = [a.x + NW + 22 + k * 24, gap];
      const stop = via.y - 16;
      return hop.state === "차단" ? { ...base, d: `${into} M${outX} ${via.y} V${stop + 5}`, faint: up, cross: [[outX, stop]], tag } : { ...base, d: `${into} ${up}`, arrow: true, tag };
    }
    if (to.length === 1) {
      const [x1, y1] = edge(a, to[0]!), [x2, y2] = edge(to[0]!, a);
      const blocked = hop.state === "차단";
      const b = to[0]!, others = [...at.values()].filter((o) => o !== a && o !== b);
      if (a.row !== b.row && others.some((o) => crosses([x1, y1], [x2, y2], o))) {  // 곧은 선이 다른 칸을 지나면 줄 사이 틈으로 돌아간다
        const down = b.row > a.row, gap = down ? a.y + NH + (ROW - NH) / 2 : a.y - (ROW - NH) / 2, bx = b.x + NW / 2, by = down ? b.y - 5 : b.y + NH + 5;
        return { ...base, d: `M${mid} ${down ? a.y + NH : a.y} V${gap} H${bx} V${by}`, cross: blocked ? [[bx, by]] : [], arrow: !blocked, tag: [(mid + bx) / 2, gap] };
      }
      return { ...base, d: `M${x1} ${y1} L${x2} ${y2}`, cross: blocked ? [[x2, y2]] : [], arrow: !blocked, tag: [(x1 + x2) / 2, (y1 + y2) / 2] };
    }
    const ends = to.map((b) => ({ s: edge(a, b), e: edge(b, a) }));
    return { ...base, fan: true, d: ends.map(({ s, e }) => `M${s[0]} ${s[1]} L${e[0]} ${e[1]}`).join(" "), cross: ends.map((x) => x.e), tag: [a.x, a.y + NH] };
  });
}

/** 선이 지나거나 표시가 붙은 자리. 나머지는 흐리게 그린다. */
export function lit(p: IncidentPath): Set<string> {
  return new Set([...p.marks.map((m) => m.id), ...p.outside.map((o) => o.id), ...p.hops.flatMap((h) => [h.from, ...(h.via ? [h.via] : []), ...(h.to.length === 1 ? h.to : [])])]);
}
