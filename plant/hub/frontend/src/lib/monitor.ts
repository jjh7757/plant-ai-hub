// 모니터링 화면(H14)의 계산. 화면 그리기와 나눠 시험한다. 시각은 "기간 시작부터 몇 초"이고, 서버의 한국 표준시를 그대로 쓴다.

export const STALE = "수집 안 됨";
export const RANGES = [[3, "최근 3시간"], [12, "최근 12시간"], [24, "최근 24시간"], [72, "최근 3일"], [168, "최근 7일"], [336, "최근 14일"]] as const;

const STATE_COLORS: Record<string, string> = { 정상: "#73BF69", 하: "#FADE2A", 중: "#FF9830", 상: "#F2495C" };
/** 상태 색(Grafana 그래프 색의 green·yellow·orange·red). 화면에서는 늘 글과 함께 쓴다. */
export const stateColor = (level: string): string => STATE_COLORS[level] ?? "#8c8f94";

/** 그래프 선 색(Grafana 그래프 색에서 골랐다). 순서를 바꾸지 않는다: 이웃한 색이 색각 이상에서도 구분되게 놓았다. */
const FEW = ["#5794F2", "#CC9D00", "#A352CC", "#56A64B"];
const MANY = ["#56A64B", "#A352CC", "#E55400", "#5794F2", "#CC9D00", "#CA95E5", "#8AB8FF", "#C0D8FF"];
export const colorsFor = (n: number): string[] => (n <= FEW.length ? FEW : MANY).slice(0, n);

const at = (start: string, sec: number) => new Date(Date.parse(start + "Z") + sec * 1000);
const two = (n: number) => String(n).padStart(2, "0");

export function clockAt(start: string, sec: number, withDay = true): string {
  const d = at(start, sec);
  const hm = `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}`;
  return withDay ? `${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())} ${hm}` : hm;
}

export function duration(sec: number): string {
  const min = Math.round(sec / 60);
  if (min < 60) return `${min}분`;
  const h = Math.floor(min / 60);
  if (h < 48) return min % 60 ? `${h}시간 ${min % 60}분` : `${h}시간`;
  return h % 24 ? `${Math.floor(h / 24)}일 ${h % 24}시간` : `${h / 24}일`;
}

/** 시작 시각부터 기준 시각까지. */
export function elapsed(since: string | null, asOf: string): string {
  if (!since) return "";
  const sec = (Date.parse(asOf + "Z") - Date.parse(since + "Z")) / 1000;
  return Number.isNaN(sec) || sec < 0 ? "" : duration(sec);
}

/** 시간 축 눈금: 정각에 맞추고, 글이 겹치지 않을 만큼만. 자정은 날짜로 쓴다. */
export function timeTicks(start: string, end: number, width: number): { t: number; text: string }[] {
  const H = 3600;
  const steps = [300, 600, 900, 1800, H, 2 * H, 3 * H, 6 * H, 12 * H, 24 * H, 48 * H, 96 * H, 192 * H];
  const step = steps.find((s) => (s / end) * width >= 60) ?? steps[steps.length - 1]!;
  const d0 = at(start, 0);
  const off = d0.getUTCHours() * H + d0.getUTCMinutes() * 60 + d0.getUTCSeconds();
  const out = [];
  for (let t = Math.ceil(off / step) * step - off; t <= end; t += step) {
    out.push({ t, text: (t + off) % (24 * H) === 0 ? clockAt(start, t).slice(0, 5) : clockAt(start, t, false) });
  }
  return out;
}

/** 값 축: 0부터 정수 눈금 다섯 안팎. */
export function valueTicks(max: number): number[] {
  const raw = Math.max(max, 1) / 4;
  const p = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, Math.ceil([1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? 10 * p));
  const out = [0];
  while (out[out.length - 1]! < max || out.length < 2) out.push(out[out.length - 1]! + step);
  return out;
}

export type Point = [number, number];

/** 점검을 거른 곳에서 선을 끊는다. 0으로 잇지 않는다. */
export function splitGaps(points: Point[], bucket: number): Point[][] {
  const out: Point[][] = [];
  for (const p of points) {
    const cur = out[out.length - 1];
    if (cur && p[0] - cur[cur.length - 1]![0] <= bucket * 2.5) cur.push(p); else out.push([p]);
  }
  return out;
}

/** 시각 t에서 가장 가까운 칸의 값. 한 칸 넘게 떨어졌으면 없음. */
export function valueAt(points: Point[], t: number, bucket: number): Point | null {
  let best: Point | null = null;
  const far = (p: Point) => Math.abs(p[0] + bucket / 2 - t);
  for (const p of points) if (!best || far(p) < far(best)) best = p;
  return best && far(best) <= bucket ? best : null;
}

/** 두 계열을 시각으로 더한다(한쪽이 없으면 있는 것만). */
export function addSeries(a: Point[], b: Point[]): Point[] {
  const m = new Map<number, number>();
  for (const [t, v] of [...a, ...b]) m.set(t, (m.get(t) ?? 0) + v);
  return [...m].sort((x, y) => x[0] - y[0]);
}
