// 도넛 차트(SVG, 외부 라이브러리 없음). 가운데 글자와 범례를 함께 그린다.
import { arcPath, colorOf, donutSlices, percentText, type DonutItem } from "../../logic/charts";

export function Donut({ items, center, size = 132, onPick, canPick, label }: {
  items: DonutItem[]; center?: string; size?: number; label: string;
  /** 조각·범례를 눌렀을 때. 없으면 누를 수 없다 */
  onPick?: (item: DonutItem) => void;
  /** 이 줄은 눌러도 열 곳이 없다(false)면 흐리게 */
  canPick?: (item: DonutItem) => boolean;
}) {
  const slices = donutSlices(items);
  const total = items.reduce((a, i) => a + (i.cnt > 0 ? i.cnt : 0), 0);
  const c = size / 2, r1 = c - 2, r0 = r1 * 0.6;
  const idx = (k: string) => Math.max(0, items.findIndex((i) => i.key === k));
  const ok = (i: DonutItem) => !!onPick && (canPick ? canPick(i) : true);
  return (
    <div className="flex flex-wrap items-center gap-3">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${label}: 총 ${total}건`}>
        {slices.length === 0 && <circle cx={c} cy={c} r={(r0 + r1) / 2} fill="none" stroke="#e4e6e9" strokeWidth={r1 - r0} />}
        {slices.map((s) => (
          <path key={s.key} d={arcPath(c, c, r0, r1, s.a0, s.a1)} fill={colorOf(s.key, idx(s.key))} fillRule="evenodd" stroke="#fff" strokeWidth={1}
            style={{ cursor: ok(s) ? "pointer" : "default" }} onClick={ok(s) ? () => onPick!(s) : undefined}>
            <title>{`${s.label} ${s.cnt}건 (${percentText(s.frac)})`}</title>
          </path>
        ))}
        <text x={c} y={c - 2} textAnchor="middle" fontSize={11} fill="#5b6168">{center ?? "총"}</text>
        <text x={c} y={c + 14} textAnchor="middle" fontSize={16} fontWeight={600} fill="#1f2328">{total}</text>
      </svg>
      <ul className="flex flex-col gap-0.5" aria-label={`${label} 범례`}>
        {items.map((i, n) => {
          const body = <><span className="inline-block h-2.5 w-2.5" style={{ background: colorOf(i.key, n) }} /><span>{i.label}</span><span className="ml-1 font-semibold">{i.cnt}</span></>;
          return (
            <li key={i.key}>
              {ok(i)
                ? <button className="flex items-center gap-1.5 hover:underline" onClick={() => onPick!(i)}>{body}</button>
                : <span className="flex items-center gap-1.5">{body}</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
