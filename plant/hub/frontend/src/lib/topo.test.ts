import { describe, expect, it } from "vitest";
import type { IncidentPath, PathHop } from "../api";
import { NH, NW, boxes, lines, lit } from "./topo";

const hop = (o: Partial<PathHop>): PathHop => ({ from: "a", to: [], state: "통과", at: "", text: "", refs: [], ...o });
const row = (name: string, ids: string[]) => ({ name, nodes: ids.map((id) => ({ id, name: id, hosts: [] })) });
const p = (hops: PathHop[], outside: string[] = []): IncidentPath => ({ rows: [row("밖", ["a", "b"]), row("접점", ["c"]), row("서버", ["d", "e", "f", "g", "relay"])],
  outside: outside.map((id) => ({ id, name: id })), marks: [], hops });

/** 선 경로(M, L, H, V)를 잘게 쪼갠 점들. */
function points(d: string): [number, number][] {
  const out: [number, number][] = [];
  let x = 0, y = 0;
  for (const [, c, v] of d.matchAll(/([MLHV])([\d. ]+)/g)) {
    const n = v!.trim().split(" ").map(Number), [nx, ny] = c === "H" ? [n[0]!, y] : c === "V" ? [x, n[0]!] : [n[0]!, n[1]!];
    if (c !== "M") for (let t = 0; t <= 1; t += 0.02) out.push([x + (nx - x) * t, y + (ny - y) * t]);
    [x, y] = [nx, ny];
  }
  return out;
}

describe("구성 그림", () => {
  it("자리가 서로 겹치지 않는다", () => {
    const bs = [...boxes(p([], ["out0", "out1"])).values()];
    for (const [i, x] of bs.entries()) for (const y of bs.slice(i + 1)) expect(Math.abs(x.x - y.x) >= NW || Math.abs(x.y - y.y) >= NH).toBe(true);
  });
  it("지나간 길은 화살표, 막힌 길은 ✕, 탐색은 상대마다 ✕", () => {
    const ls = lines(p([hop({ to: ["c"] }), hop({ to: ["c"], state: "차단" }), hop({ from: "d", to: ["a", "b", "c"], state: "차단" }), hop({ from: "d" })]));
    expect(ls.map((l) => [l.arrow, l.cross.length, l.fan])).toEqual([[true, 0, false], [false, 1, false], [false, 3, true], [false, 0, false]]);
    expect(ls[3]!.d).toBe("");
  });
  it("막힌 메일은 발송 서버 앞에서 끊고 나머지 길은 흐리게 잇는다", () => {
    const x = p([hop({ from: "d", to: ["out0"], via: "relay", state: "차단" }), hop({ from: "d", to: ["out1"], via: "relay" })], ["out0", "out1"]);
    const [cut, sent] = lines(x);
    expect([cut!.arrow, cut!.cross.length, !!cut!.faint]).toEqual([false, 1, true]);
    expect([sent!.arrow, sent!.cross.length, !!sent!.faint]).toEqual([true, 0, false]);
    expect([...lit(x)].sort()).toEqual(["d", "out0", "out1", "relay"]);
  });
  it("DB 로그 경보의 선은 다른 칸을 가로지르지 않고 번호가 칸이나 다른 번호와 겹치지 않는다", () => {
    const rows = [["회사 밖", ["attacker", "partner"]], ["외부 접점", ["remote", "mx"]], ["사용자", ["desktop", "vdi", "pc", "pop"]], ["업무 시스템", ["erp", "pms", "mes", "gw"]],
      ["서버", ["app", "db", "dc01", "dns", "relay"]], ["관리", ["aihub", "llm", "backupsrv", "jump"]]] as const;
    for (const from of ["backupsrv", "erp", "pms", "mes", "gw", "app"]) {
      const x: IncidentPath = { rows: rows.map(([n, ids]) => row(n, [...ids])), outside: [],
        marks: [{ id: "db", level: "이상", text: "로그 92%" }, { id: from, level: "주의", text: "" }], hops: [hop({ from, to: ["db"], state: from === "backupsrv" ? "차단" : "통과" })] };
      const [l] = lines(x), bs = boxes(x), pts = points(l!.d);
      for (const [id, b] of bs) {
        if (id === from || id === "db") continue;
        for (const [px, py] of pts) expect(px > b.x && px < b.x + NW && py > b.y && py < b.y + NH, `${from} → db 선이 ${id} 칸을 지난다`).toBe(false);
      }
      const [tx, ty] = l!.tag;
      for (const [id, b] of bs) if (id !== from && id !== "db") expect(tx + 8.5 > b.x && tx - 8.5 < b.x + NW && ty + 8.5 > b.y && ty - 8.5 < b.y + NH, `번호가 ${id} 칸과 겹친다`).toBe(false);
    }
  });
});
