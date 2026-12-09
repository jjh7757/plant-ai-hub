import { describe, expect, it } from "vitest";
import type { ProcItem } from "../api/types";
import { NODE_H, NODE_W, edgePoints, groupByBundle, layoutProc, linksOf } from "./proc";

const it_ = (serl: number, extra: Partial<ProcItem> = {}): ProcItem => ({ serl, name: `n${serl}`, kind: "직접 입력", ...extra });

describe("프로세스 메뉴 그림", () => {
  it("links가 비면 serl 순서대로 잇는다", () => {
    expect(linksOf({ items: [it_(3), it_(1), it_(2)], links: [] })).toEqual([{ from: 1, to: 2 }, { from: 2, to: 3 }]);
    expect(linksOf({ items: [it_(1), it_(2)], links: [{ from: 2, to: 1 }] })).toEqual([{ from: 2, to: 1 }]);
  });
  it("x·y가 없는 요소는 자동 배치하고 있으면 그대로 둔다", () => {
    const { nodes } = layoutProc([it_(1), it_(2, { x: 500, y: 300 }), it_(3)]);
    expect(nodes[1]).toMatchObject({ x: 500, y: 300 });
    expect(nodes[0].x).toBeLessThan(nodes[2].x);
  });
  it("자동 배치는 줄마다 방향이 바뀐다", () => {
    const { nodes } = layoutProc([1, 2, 3, 4, 5, 6].map((n) => it_(n)));
    expect(nodes[4].x).toBe(nodes[3].x); // 둘째 줄은 오른쪽 끝에서 시작
    expect(nodes[4].y).toBeGreaterThan(nodes[3].y);
  });
  it("연결선은 사각형 가장자리에서 시작하고 끝난다", () => {
    const a = { item: it_(1), x: 0, y: 0 }, b = { item: it_(2), x: 300, y: 0 };
    const e = edgePoints(a, b);
    expect(e.x1).toBeCloseTo(NODE_W);
    expect(e.x2).toBeCloseTo(300);
    expect(e.y1).toBeCloseTo(NODE_H / 2);
  });
  it("묶음 순서", () => {
    const m = (id: string, bundle: string) => ({ id, name: id, bundle, items: [], links: [] });
    expect(groupByBundle([m("a", "도입"), m("b", "업무처리"), m("c", "기타")]).map((g) => g.bundle)).toEqual(["업무처리", "도입", "기타"]);
  });
});
