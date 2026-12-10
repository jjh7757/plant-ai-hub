// 06-03 계보도의 그림 계산 (MES 06 5.3절). 화면(TrGraph.tsx)이 그리기 전에 쓰는 순수 함수 모음이라 DOM 없이 시험한다.
//  - 배치: 마디의 `depth`마다 한 열. 아래(재료 쪽, 음수)가 왼쪽, 위(제품 쪽, 양수)가 오른쪽이라 간선(from = 아래 → to = 위)이 왼쪽에서 오른쪽으로 흐른다.
//  - 묶기: 같은 부모 밑의 같은 종류 형제 마디가 30개를 넘으면 "피스 46개"처럼 한 상자로 접는다(누르면 펼친다).

export interface GNode {
  node_seq: number;
  kind: string | null;
  kind_cd: string;
  key: string;
  label: string | null;
  state: string | null;
  pjt_no: string | null;
  unit_no: string | null;
  depth: number;
  side?: string | null;
  plant_seq?: number | null;
  is_void?: boolean;
  ref_table?: string | null;
  ref_seq?: number | null;
  /** 묶음 상자일 때만 있다 */
  group?: { id: string; kind: string; count: number; members: number[] };
}

export interface GEdge {
  edge_seq: number;
  kind: string | null;
  class: string | null;
  from: number;
  to: number;
  repair_rev: number | null;
  attr: string | null;
  at: string | null;
  is_void?: boolean;
}

export const GROUP_LIMIT = 30;
export const BOX_W = 176;
export const BOX_H = 52;
export const GAP_X = 72;
export const GAP_Y = 14;
export const PAD = 24;

// ---------------------------------------------------------------- 묶기

/** 부모 = 이어진 마디 중 |depth|가 더 작은 것(바로 앞 단계를 먼저, 같은 쪽 부호를 먼저). 중심·부모 없는 마디는 null */
function parentOf(n: GNode, adj: Map<number, number[]>, byId: Map<number, GNode>): number | null {
  const an = Math.abs(n.depth);
  let best: GNode | null = null;
  let bestScore = Infinity;
  for (const id of adj.get(n.node_seq) ?? []) {
    const m = byId.get(id);
    if (!m) continue;
    const am = Math.abs(m.depth);
    if (am >= an) continue;
    const sameSide = m.depth === 0 || Math.sign(m.depth) === Math.sign(n.depth);
    const score = (an - am) * 10 + (sameSide ? 0 : 5);
    if (score < bestScore || (score === bestScore && best && m.node_seq < best.node_seq)) { best = m; bestScore = score; }
  }
  return best ? best.node_seq : null;
}

/** 30개를 넘어 묶을 수 있는 형제 묶음의 id */
export function groupIds(nodes: GNode[], edges: GEdge[], limit = GROUP_LIMIT): string[] {
  return Array.from(findGroups(nodes, edges, limit).groups.keys());
}

function findGroups(nodes: GNode[], edges: GEdge[], limit: number) {
  const byId = new Map(nodes.map((n) => [n.node_seq, n]));
  const adj = new Map<number, number[]>();
  for (const e of edges) {
    if (!byId.has(e.from) || !byId.has(e.to)) continue;
    (adj.get(e.from) ?? adj.set(e.from, []).get(e.from)!).push(e.to);
    (adj.get(e.to) ?? adj.set(e.to, []).get(e.to)!).push(e.from);
  }
  const parent = new Map<number, number | null>();
  const buckets = new Map<string, GNode[]>();
  for (const n of nodes) {
    const p = parentOf(n, adj, byId);
    parent.set(n.node_seq, p);
    if (p === null) continue;
    const id = `${p}|${n.kind ?? n.kind_cd}|${Math.sign(n.depth)}`;
    (buckets.get(id) ?? buckets.set(id, []).get(id)!).push(n);
  }
  const groups = new Map<string, GNode[]>();
  for (const [id, ms] of buckets) if (ms.length > limit) groups.set(id, ms);
  return { groups, parent, byId };
}

export interface Collapsed { nodes: GNode[]; edges: GEdge[] }

/** 30개를 넘는 형제 묶음을 한 상자로 접는다. `expanded`에 든 묶음 id와 `expandAll`이면 펼친 채 둔다. */
export function collapseSiblings(nodes: GNode[], edges: GEdge[], expanded: ReadonlySet<string>, expandAll = false, limit = GROUP_LIMIT): Collapsed {
  if (expandAll) return { nodes, edges };
  const { groups, parent, byId } = findGroups(nodes, edges, limit);
  const closed = Array.from(groups.entries()).filter(([id]) => !expanded.has(id));
  if (!closed.length) return { nodes, edges };

  const memberGroup = new Map<number, string>();
  for (const [id, ms] of closed) for (const m of ms) memberGroup.set(m.node_seq, id);

  // 부모가 안 보이면 자식도 안 보인다. 부모가 항상 |depth|가 작으니 |depth| 순으로 한 번 훑는다.
  const visible = new Map<number, boolean>();
  for (const n of [...nodes].sort((a, b) => Math.abs(a.depth) - Math.abs(b.depth))) {
    const p = parent.get(n.node_seq) ?? null;
    visible.set(n.node_seq, !memberGroup.has(n.node_seq) && (p === null || visible.get(p) === true));
  }

  const virtualId = new Map<string, number>();
  const out: GNode[] = nodes.filter((n) => visible.get(n.node_seq));
  let seq = 0;
  for (const [id, ms] of closed) {
    const p = parent.get(ms[0]!.node_seq) ?? null;
    if (p !== null && visible.get(p) !== true) continue; // 부모가 이미 접힌 안쪽
    seq -= 1;
    virtualId.set(id, seq);
    const first = ms[0]!;
    const kind = first.kind ?? first.kind_cd;
    out.push({
      node_seq: seq, kind, kind_cd: first.kind_cd, key: id, label: `${kind} ${ms.length}개`, state: null, pjt_no: null, unit_no: null,
      depth: first.depth, side: first.side ?? null, group: { id, kind, count: ms.length, members: ms.map((m) => m.node_seq) },
    });
  }

  const idOf = (n: number): number | null => {
    const g = memberGroup.get(n);
    if (g !== undefined) return virtualId.get(g) ?? null;
    return visible.get(n) ? n : null;
  };
  const seen = new Set<string>();
  const outEdges: GEdge[] = [];
  for (const e of edges) {
    if (!byId.has(e.from) || !byId.has(e.to)) continue;
    const f = idOf(e.from);
    const t = idOf(e.to);
    if (f === null || t === null || f === t) continue;
    const k = `${f}>${t}>${e.kind}>${e.class}`;
    if (seen.has(k)) continue;
    seen.add(k);
    outEdges.push({ ...e, from: f, to: t });
  }
  return { nodes: out, edges: outEdges };
}

// ---------------------------------------------------------------- 배치

export interface Box { node_seq: number; x: number; y: number; w: number; h: number; col: number; node: GNode }
export interface Link { edge_seq: number; x1: number; y1: number; x2: number; y2: number; edge: GEdge; loop: boolean }
export interface Layout { boxes: Box[]; links: Link[]; width: number; height: number; columns: number[] }

/** 깊이별 한 열로 놓는다. 같은 열 안의 차례는 이미 놓인(중심에 가까운) 열의 이웃 높이 평균으로 정한다. 마디는 겹치지 않는다. */
export function layout(nodes: GNode[], edges: GEdge[]): Layout {
  if (!nodes.length) return { boxes: [], links: [], width: PAD * 2, height: PAD * 2, columns: [] };
  const columns = Array.from(new Set(nodes.map((n) => n.depth))).sort((a, b) => a - b);
  const colOf = new Map(columns.map((d, i) => [d, i]));
  const centerCol = Math.max(0, columns.findIndex((d) => d >= 0)); // 중심(0)이 없으면 0 이상 첫 열
  const byCol: GNode[][] = columns.map(() => []);
  for (const n of nodes) byCol[colOf.get(n.depth)!]!.push(n);
  const maxCount = Math.max(...byCol.map((c) => c.length));
  const step = BOX_H + GAP_Y;

  const nbrs = new Map<number, number[]>();
  for (const e of edges) {
    (nbrs.get(e.from) ?? nbrs.set(e.from, []).get(e.from)!).push(e.to);
    (nbrs.get(e.to) ?? nbrs.set(e.to, []).get(e.to)!).push(e.from);
  }
  const yOf = new Map<number, number>();
  const placed = new Set<number>();
  const colOrder = Array.from(columns.keys()).sort((a, b) => Math.abs(a - centerCol) - Math.abs(b - centerCol) || a - b);
  const boxes: Box[] = [];
  for (const c of colOrder) {
    const list = byCol[c]!;
    const idx = new Map(list.map((n, i) => [n.node_seq, i]));
    const rank = (n: GNode) => {
      const ys = (nbrs.get(n.node_seq) ?? []).filter((q) => placed.has(q)).map((q) => yOf.get(q)!);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : null;
    };
    const keyed = list.map((n) => ({ n, r: rank(n) }));
    const sorted = keyed.some((k) => k.r !== null)
      ? [...keyed].sort((a, b) => (a.r ?? Infinity) - (b.r ?? Infinity) || idx.get(a.n.node_seq)! - idx.get(b.n.node_seq)!).map((k) => k.n)
      : list;
    const top = PAD + ((maxCount - list.length) * step) / 2;
    sorted.forEach((n, i) => {
      const y = top + i * step;
      yOf.set(n.node_seq, y + BOX_H / 2);
      boxes.push({ node_seq: n.node_seq, x: PAD + c * (BOX_W + GAP_X), y, w: BOX_W, h: BOX_H, col: c, node: n });
    });
    for (const n of list) placed.add(n.node_seq);
  }

  const box = new Map(boxes.map((b) => [b.node_seq, b]));
  const links: Link[] = [];
  for (const e of edges) {
    const a = box.get(e.from);
    const b = box.get(e.to);
    if (!a || !b) continue;
    const y1 = a.y + a.h / 2;
    const y2 = b.y + b.h / 2;
    if (a.col < b.col) links.push({ edge_seq: e.edge_seq, x1: a.x + a.w, y1, x2: b.x, y2, edge: e, loop: false });
    else if (a.col > b.col) links.push({ edge_seq: e.edge_seq, x1: a.x, y1, x2: b.x + b.w, y2, edge: e, loop: false });
    else links.push({ edge_seq: e.edge_seq, x1: a.x + a.w, y1, x2: b.x + b.w, y2, edge: e, loop: true });
  }
  return {
    boxes: boxes.sort((p, q) => p.col - q.col || p.y - q.y),
    links,
    width: PAD * 2 + columns.length * BOX_W + (columns.length - 1) * GAP_X,
    height: PAD * 2 + maxCount * BOX_H + (maxCount - 1) * GAP_Y,
    columns,
  };
}

/** 간선의 SVG 경로(곡선). 같은 열 안의 간선은 오른쪽으로 부풀린다. */
export function linkPath(l: Link): string {
  if (l.loop) {
    const bulge = 36;
    return `M${l.x1},${l.y1} C${l.x1 + bulge},${l.y1} ${l.x2 + bulge},${l.y2} ${l.x2},${l.y2}`;
  }
  const mx = (l.x1 + l.x2) / 2;
  return `M${l.x1},${l.y1} C${mx},${l.y1} ${mx},${l.y2} ${l.x2},${l.y2}`;
}

// ---------------------------------------------------------------- 색·모양

export type Tone = "bad" | "warn" | "ok" | "none";

/** 상태 글의 색 계열(5.3절): 불합격·미결 부적합·불일치 = 빨강, 검사대기·미판정 = 노랑, 합격·완성·종결 = 초록 */
export function stateTone(state: string | null | undefined): Tone {
  const s = (state ?? "").trim();
  if (!s) return "none";
  if (/불합격|불일치|미결|반려|부적합/.test(s)) return "bad";
  if (/검사대기|미판정|대기|요청|보류|진행|진행중|작성|열림|원본 대기/.test(s)) return "warn";
  if (/합격|완성|종결|완료|일치|확정/.test(s)) return "ok";
  return "none";
}

export const TONE_COLOR: Record<Tone, { stroke: string; text: string }> = {
  bad: { stroke: "#b3261e", text: "#b3261e" },
  warn: { stroke: "#b7791f", text: "#8a5a00" },
  ok: { stroke: "#2e7d32", text: "#2e7d32" },
  none: { stroke: "#8a9099", text: "#5b6168" },
};

export interface KindStyle { icon: string; fill: string; pill: boolean }

const KIND_STYLES: Record<string, KindStyle> = {
  프로젝트: { icon: "프", fill: "#455a64", pill: false },
  호기: { icon: "호", fill: "#546e7a", pill: false },
  생산계획: { icon: "계", fill: "#5d4037", pill: false },
  생산Lot: { icon: "L", fill: "#6a1b9a", pill: false },
  작업지시: { icon: "지", fill: "#00695c", pill: false },
  이음: { icon: "이", fill: "#2c5f8e", pill: false },
  피스: { icon: "피", fill: "#ef6c00", pill: false },
  식별표: { icon: "표", fill: "#f57f17", pill: false },
  자재Lot: { icon: "자", fill: "#8d6e63", pill: false },
  용해번호: { icon: "용", fill: "#c62828", pill: false },
  용접사: { icon: "사", fill: "#3949ab", pill: true },
  WPS: { icon: "W", fill: "#1565c0", pill: true },
  PWHT차지: { icon: "차", fill: "#ad1457", pill: true },
  검사: { icon: "검", fill: "#00838f", pill: true },
  부적합: { icon: "부", fill: "#d84315", pill: true },
};
const FALLBACK_STYLE: KindStyle = { icon: "·", fill: "#78909c", pill: false };
export const kindStyle = (kind: string | null | undefined): KindStyle => KIND_STYLES[kind ?? ""] ?? FALLBACK_STYLE;
export const KIND_LEGEND = Object.entries(KIND_STYLES).map(([kind, st]) => ({ kind, ...st }));

/** 호기번호의 끝 두 자리(상자에 보이는 값). 없으면 빈 글 */
export const unitTail = (unit: string | null | undefined): string => (unit ? unit.slice(-2) : "");

/** 상자 안 글을 폭에 맞게 줄인다(글자 수 기준) */
export const clip = (s: string, max: number): string => (s.length > max ? `${s.slice(0, Math.max(1, max - 1))}…` : s);

// ---------------------------------------------------------------- Jump 조건 → 조회조건 칸

export interface GraphForm { plant: number | ""; kind: string; key: string; dir: string; depth: number; records: boolean }

const truthy = (v: unknown, fb: boolean): boolean => (v === undefined || v === null || v === "" ? fb : !(v === false || v === "false" || v === "0" || v === 0 || v === "N"));

/** 06-01·06-02 Jump [계보도]가 넘기는 조건(`plant_seq`·`center_kind`·`center_key`·`direction`·`depth`·`show_records`)을 칸 값으로. 없는 키는 기본값 */
export function condToForm(cond: Record<string, unknown> | null | undefined, base: GraphForm): GraphForm {
  const c = cond ?? {};
  const plant = Number(c.plant_seq);
  const depth = Number(c.depth);
  return {
    plant: c.plant_seq !== undefined && c.plant_seq !== null && c.plant_seq !== "" && Number.isFinite(plant) ? plant : base.plant,
    kind: c.center_kind ? String(c.center_kind) : base.kind,
    key: c.center_key ? String(c.center_key).trim() : base.key,
    dir: c.direction ? String(c.direction) : base.dir,
    depth: Number.isFinite(depth) && depth >= 1 ? depth : base.depth,
    records: truthy(c.show_records, base.records),
  };
}

/** 조건으로 바로 조회할 수 있나(공장·중심 값이 다 있나) */
export const canAutoRun = (f: GraphForm): boolean => f.plant !== "" && f.key.trim() !== "";
