import { describe, expect, it } from "vitest";
import type { IncidentPath, PathHop } from "../api";
import { NH, NW, boxes, lines, lit } from "./topo";

const hop = (o: Partial<PathHop>): PathHop => ({ from: "a", to: [], state: "통과", at: "", text: "", refs: [], ...o });
const row = (name: string, ids: string[]) => ({ name, nodes: ids.map((id) => ({ id, name: id, hosts: [] })) });
const p = (hops: PathHop[], outside: string[] = []): IncidentPath => ({ rows: [row("밖", ["a", "b"]), row("접점", ["c"]), row("서버", ["d", "e", "f", "g", "relay"])],
  outside: outside.map((id) => ({ id, name: id })), marks: [], hops });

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
});
