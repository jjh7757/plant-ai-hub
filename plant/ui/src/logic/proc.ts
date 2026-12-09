// 프로세스 메뉴 그림의 배치와 연결선 계산(규격 2.5절).
import type { ProcItem, ProcLink, ProcMenu } from "../api/types";

export const NODE_W = 168;
export const NODE_H = 54;
const COLS = 4;
const GAP_X = 64;
const GAP_Y = 56;
const PAD = 24;

export interface Placed { item: ProcItem; x: number; y: number }

/** x·y가 있는 요소는 그대로(px), 없는 요소는 순서대로 격자에 자동 배치한다. */
export function layoutProc(items: ProcItem[]): { nodes: Placed[]; width: number; height: number } {
  const nodes: Placed[] = items.map((item, i) => {
    const hasPos = typeof item.x === "number" && typeof item.y === "number";
    // 자동 배치는 줄마다 방향을 바꿔(뱀 모양) 줄 끝에서 다음 줄로 이어지는 화살표가 짧게 내려가도록 한다.
    const row = Math.floor(i / COLS);
    const col = row % 2 === 0 ? i % COLS : COLS - 1 - (i % COLS);
    return {
      item,
      x: hasPos ? (item.x as number) : PAD + col * (NODE_W + GAP_X),
      y: hasPos ? (item.y as number) : PAD + row * (NODE_H + GAP_Y),
    };
  });
  const width = Math.max(0, ...nodes.map((n) => n.x + NODE_W)) + PAD;
  const height = Math.max(0, ...nodes.map((n) => n.y + NODE_H)) + PAD;
  return { nodes, width, height };
}

/** `links`가 비어 있으면 요소를 순서대로 잇는다. */
export function linksOf(menu: Pick<ProcMenu, "items" | "links">): ProcLink[] {
  if (menu.links?.length) return menu.links;
  const items = [...menu.items].sort((a, b) => a.serl - b.serl);
  return items.slice(1).map((it, i) => ({ from: items[i].serl, to: it.serl }));
}

/** 두 사각형의 중심을 잇는 선이 각 사각형의 가장자리와 만나는 점 */
export function edgePoints(a: Placed, b: Placed): { x1: number; y1: number; x2: number; y2: number } {
  const ax = a.x + NODE_W / 2, ay = a.y + NODE_H / 2, bx = b.x + NODE_W / 2, by = b.y + NODE_H / 2;
  const dx = bx - ax, dy = by - ay;
  const clip = (sx: number, sy: number) => {
    if (dx === 0 && dy === 0) return 1;
    const tx = dx === 0 ? Infinity : (NODE_W / 2) / Math.abs(dx);
    const ty = dy === 0 ? Infinity : (NODE_H / 2) / Math.abs(dy);
    void sx; void sy;
    return Math.min(tx, ty);
  };
  const t = clip(ax, ay);
  return { x1: ax + dx * t, y1: ay + dy * t, x2: bx - dx * t, y2: by - dy * t };
}

export const BUNDLE_ORDER = ["업무처리", "적기 마감", "경영개선", "기본정보", "도입"];

/** 묶음별로 프로세스 메뉴를 나눈다. 정해진 순서의 묶음이 먼저, 그 밖의 묶음은 뒤에. */
export function groupByBundle(menus: ProcMenu[]): { bundle: string; menus: ProcMenu[] }[] {
  const names = [...BUNDLE_ORDER, ...new Set(menus.map((m) => m.bundle).filter((b) => !BUNDLE_ORDER.includes(b)))];
  return names.map((bundle) => ({ bundle, menus: menus.filter((m) => m.bundle === bundle) })).filter((g) => g.menus.length);
}
