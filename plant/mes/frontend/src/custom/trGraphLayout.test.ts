import { describe, expect, it } from "vitest";
import { canAutoRun, condToForm, type GraphForm } from "./trGraphLayout";
import { BOX_H, BOX_W, collapseSiblings, kindStyle, layout, linkPath, stateTone, unitTail, type GEdge, type GNode } from "./trGraphLayout";

const node = (seq: number, depth: number, kind = "피스", o: Partial<GNode> = {}): GNode => ({
  node_seq: seq, kind, kind_cd: "6501000", key: `K${seq}`, label: null, state: null, pjt_no: null, unit_no: null, depth, ...o,
});
const edge = (seq: number, from: number, to: number, o: Partial<GEdge> = {}): GEdge => ({
  edge_seq: seq, kind: "소속", class: "계보", from, to, repair_rev: null, attr: null, at: null, ...o,
});

describe("layout", () => {
  const nodes = [node(1, -1, "식별표"), node(2, 0, "피스"), node(3, 1, "이음"), node(4, 1, "이음"), node(5, 2, "호기")];
  const edges = [edge(10, 1, 2), edge(11, 2, 3), edge(12, 2, 4), edge(13, 3, 5)];

  it("같은 깊이의 마디는 한 열에 놓인다", () => {
    const l = layout(nodes, edges);
    const xOf = (s: number) => l.boxes.find((b) => b.node_seq === s)!.x;
    expect(xOf(3)).toBe(xOf(4));
    expect(new Set(l.boxes.map((b) => b.x)).size).toBe(4);
    expect(l.columns).toEqual([-1, 0, 1, 2]);
    expect(xOf(1)).toBeLessThan(xOf(2)); // 재료 쪽(음수)이 왼쪽
    expect(xOf(2)).toBeLessThan(xOf(5));
  });

  it("마디가 서로 겹치지 않는다", () => {
    const many = Array.from({ length: 12 }, (_, i) => node(100 + i, i % 3 === 0 ? 1 : 2));
    const l = layout([node(1, 0), ...many], many.map((m, i) => edge(500 + i, 1, m.node_seq)));
    for (const a of l.boxes) {
      for (const b of l.boxes) {
        if (a === b) continue;
        const overlapX = a.x < b.x + b.w && b.x < a.x + a.w;
        const overlapY = a.y < b.y + b.h && b.y < a.y + a.h;
        expect(overlapX && overlapY).toBe(false);
      }
    }
    expect(l.boxes.every((b) => b.x >= 0 && b.y >= 0 && b.x + b.w <= l.width && b.y + b.h <= l.height)).toBe(true);
  });

  it("간선은 from 상자 오른쪽 가운데에서 to 상자 왼쪽 가운데로 간다", () => {
    const l = layout(nodes, edges);
    const a = l.boxes.find((b) => b.node_seq === 1)!;
    const b = l.boxes.find((b2) => b2.node_seq === 2)!;
    const k = l.links.find((x) => x.edge_seq === 10)!;
    expect([k.x1, k.y1, k.x2, k.y2]).toEqual([a.x + BOX_W, a.y + BOX_H / 2, b.x, b.y + BOX_H / 2]);
    expect(l.links).toHaveLength(4);
    expect(linkPath(k).startsWith(`M${k.x1},${k.y1}`)).toBe(true);
  });

  it("없는 마디로 가는 간선과 빈 입력을 견딘다", () => {
    expect(layout([node(1, 0)], [edge(1, 1, 99)]).links).toHaveLength(0);
    const e = layout([], []);
    expect(e.boxes).toEqual([]);
    expect(e.width).toBeGreaterThan(0);
  });

  it("같은 열 안의 간선은 오른쪽으로 돌아 이어진다", () => {
    const l = layout([node(1, 1), node(2, 1)], [edge(1, 1, 2)]);
    expect(l.links[0]!.loop).toBe(true);
    expect(l.links[0]!.x1).toBe(l.links[0]!.x2);
  });
});

describe("collapseSiblings", () => {
  const center = node(1, 0, "식별표");
  const pieces = Array.from({ length: 46 }, (_, i) => node(100 + i, -1, "피스"));
  const edges = pieces.map((p, i) => edge(200 + i, p.node_seq, 1));
  const grand = node(900, -2, "용해번호");
  const gEdge = edge(901, 900, 100);

  it("형제 30개 초과는 한 상자로 접고 이름은 '피스 46개'", () => {
    const r = collapseSiblings([center, ...pieces], edges, new Set());
    expect(r.nodes).toHaveLength(2);
    const g = r.nodes.find((n) => n.group)!;
    expect(g.label).toBe("피스 46개");
    expect(g.group!.count).toBe(46);
    expect(r.edges).toHaveLength(1);
    expect(r.edges[0]!.to).toBe(1);
    expect(r.edges[0]!.from).toBe(g.node_seq);
  });

  it("묶음 안쪽의 더 먼 마디는 같이 숨고, 펼치면 모두 보인다", () => {
    const all = [center, ...pieces, grand];
    const es = [...edges, gEdge];
    const closed = collapseSiblings(all, es, new Set());
    expect(closed.nodes.some((n) => n.node_seq === 900)).toBe(false);
    const id = closed.nodes.find((n) => n.group)!.group!.id;
    const open = collapseSiblings(all, es, new Set([id]));
    expect(open.nodes).toHaveLength(all.length);
    expect(collapseSiblings(all, es, new Set(), true).nodes).toHaveLength(all.length);
  });

  it("30개 이하는 접지 않는다", () => {
    const few = pieces.slice(0, 30);
    expect(collapseSiblings([center, ...few], edges.slice(0, 30), new Set()).nodes).toHaveLength(31);
  });
});

describe("상태 색·모양", () => {
  it("5.3절 색 구분", () => {
    expect(stateTone("불합격")).toBe("bad");
    expect(stateTone("불일치")).toBe("bad");
    expect(stateTone("미결")).toBe("bad");
    expect(stateTone("검사대기")).toBe("warn");
    expect(stateTone("미판정")).toBe("warn");
    expect(stateTone("합격")).toBe("ok");
    expect(stateTone("완성")).toBe("ok");
    expect(stateTone("종결")).toBe("ok");
    expect(stateTone(null)).toBe("none");
  });
  it("종류별 모양과 호기 끝 두 자리", () => {
    expect(kindStyle("용접사").pill).toBe(true);
    expect(kindStyle("피스").pill).toBe(false);
    expect(kindStyle("없는종류").icon).toBe("·");
    expect(unitTail("HPEV-CW-017")).toBe("17");
    expect(unitTail(null)).toBe("");
  });
});

describe("Jump 조건 → 칸", () => {
  const base: GraphForm = { plant: "", kind: "식별표", key: "", dir: "둘 다", depth: 3, records: true };
  it("06-01·06-02 Jump 조건을 칸에 채운다", () => {
    const f = condToForm({ plant_seq: 1, center_kind: "이음", center_key: " HPEV-CW-017 ", direction: "아래로" }, base);
    expect(f).toEqual({ plant: 1, kind: "이음", key: "HPEV-CW-017", dir: "아래로", depth: 3, records: true });
    expect(canAutoRun(f)).toBe(true);
  });
  it("없는 키는 기본값, 깊이·기록 간선은 받는다", () => {
    expect(condToForm({ depth: "5", show_records: "false" }, base)).toMatchObject({ depth: 5, records: false, kind: "식별표" });
    expect(canAutoRun(condToForm(undefined, base))).toBe(false);
  });
});
