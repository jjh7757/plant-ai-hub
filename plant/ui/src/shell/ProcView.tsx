// 프로세스 메뉴 그림: 목적·개요와, 그림 요소를 화살표로 이은 흐름도. 단순한 도형과 글자만 쓴다.
import { useMemo } from "react";
import type { ProcItem, ProcMenu } from "../api/types";
import { findLeaf, unavailableReason } from "../logic/nav";
import { NODE_H, NODE_W, edgePoints, layoutProc, linksOf } from "../logic/proc";
import { useDialogs } from "./Dialogs";
import { useShell } from "./ShellContext";

/** 요소 종류 11가지: 모양과 짧은 표식으로 구분한다 */
const KINDS: Record<string, { mark: string; dash?: boolean }> = {
  "직접 입력": { mark: "입" }, "대상조회": { mark: "조" }, "점프 후 입력": { mark: "점" }, "현황 조회": { mark: "현" },
  "일괄 입력": { mark: "일" }, "그래픽 조회": { mark: "그" }, "동일 모듈": { mark: "동" }, "타 모듈": { mark: "타", dash: true },
  "판단": { mark: "판" }, "수작업": { mark: "수", dash: true }, "출력": { mark: "출" },
};

function Shape({ kind, w, h, dim }: { kind: string; w: number; h: number; dim: boolean }) {
  const common = { fill: "#fff", stroke: dim ? "#9aa0a6" : "var(--color-accent)", strokeWidth: 1.4, strokeDasharray: KINDS[kind]?.dash ? "5 3" : undefined } as const;
  switch (kind) {
    case "동일 모듈": case "타 모듈": return <rect width={w} height={h} rx={h / 2} {...common} />;
    case "판단": return <polygon points={`${w / 2},0 ${w},${h / 2} ${w / 2},${h} 0,${h / 2}`} {...common} />;
    case "출력": return <polygon points={`0,0 ${w - 14},0 ${w},14 ${w},${h} 0,${h}`} {...common} />;
    case "일괄 입력": return <><rect x={5} y={-4} width={w - 5} height={h} {...common} fill="#eef0f2" /><rect y={0} width={w - 5} height={h} {...common} /></>;
    case "현황 조회": return <rect width={w} height={h} rx={8} {...common} />;
    case "그래픽 조회": return <><rect width={w} height={h} {...common} /><path d={`M10 ${h - 10} L28 ${h - 24} L42 ${h - 14} L60 ${h - 34}`} fill="none" stroke={common.stroke} strokeWidth={1.2} /></>;
    case "대상조회": return <><rect width={w} height={h} {...common} /><line x1={8} y1={0} x2={8} y2={h} stroke={common.stroke} /></>;
    case "점프 후 입력": return <><rect width={w} height={h} {...common} /><polygon points={`${w - 18},${h / 2 - 6} ${w - 6},${h / 2} ${w - 18},${h / 2 + 6}`} fill={common.stroke} /></>;
    default: return <rect width={w} height={h} {...common} />;
  }
}

function wrap(name: string, per = 11): string[] {
  const out: string[] = [];
  for (let i = 0; i < name.length && out.length < 3; i += per) out.push(name.slice(i, i + per));
  return out;
}

export function ProcView({ menu }: { menu: ProcMenu }) {
  const shell = useShell();
  const { notify } = useDialogs();
  const { nodes, width, height } = useMemo(() => layoutProc(menu.items), [menu.items]);
  const byId = useMemo(() => new Map(nodes.map((n) => [n.item.serl, n])), [nodes]);
  const links = useMemo(() => linksOf(menu), [menu]);

  /** 화면이 연결된 요소가 지금 열 수 있는 상태인지. 연결이 없으면 null(누를 일 없음). */
  const reasonOf = (it: ProcItem) => (it.program_id ? unavailableReason(findLeaf(shell.menu, it.program_id)) : null);

  function click(it: ProcItem) {
    if (it.target_menu_id) {
      if (!shell.procMenus.some((m) => m.id === it.target_menu_id)) { notify("없는 프로세스 메뉴입니다.", "error"); return; }
      shell.openProc(it.target_menu_id); return;
    }
    if (!it.program_id) return;
    const reason = reasonOf(it);
    if (reason) { notify(reason, "error"); return; }
    shell.openScreen({ programId: it.program_id });
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 overflow-auto p-3">
      <div className="panel shrink-0 p-3">
        <div className="mb-1 text-[14px] font-semibold">{menu.name}</div>
        <div className="mb-1 text-ink-2">{menu.bundle}{menu.main_menu ? ` · ${menu.main_menu}` : ""}</div>
        {menu.purpose && <div className="mb-1"><span className="lbl">목적 </span>{menu.purpose}</div>}
        {menu.overview && <div style={{ whiteSpace: "pre-wrap" }}><span className="lbl">개요 </span>{menu.overview}</div>}
      </div>
      <div className="panel min-h-[200px] flex-1 overflow-auto">
        <svg width={Math.max(width, 400)} height={Math.max(height, 120)} role="img" aria-label={`${menu.name} 흐름도`}>
          <defs>
            <marker id="proc-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0 0 L10 5 L0 10 z" fill="#5b6168" />
            </marker>
          </defs>
          {links.map((l, i) => {
            const a = byId.get(l.from), b = byId.get(l.to);
            if (!a || !b) return null;
            const e = edgePoints(a, b);
            return (
              <g key={i}>
                <line x1={e.x1} y1={e.y1} x2={e.x2} y2={e.y2} stroke="#5b6168" strokeWidth={1.3} strokeDasharray={l.dashed ? "5 4" : undefined} markerEnd="url(#proc-arrow)" />
                {l.label && <text x={(e.x1 + e.x2) / 2} y={(e.y1 + e.y2) / 2 - 4} textAnchor="middle" fontSize={11} fill="#5b6168">{l.label}</text>}
              </g>
            );
          })}
          {nodes.map(({ item, x, y }) => {
            const reason = reasonOf(item);
            const dim = !!reason;
            const clickable = !!item.target_menu_id || (!!item.program_id);
            const lines = wrap(item.name);
            return (
              <g key={item.serl} transform={`translate(${x},${y})`} opacity={dim ? 0.45 : 1} style={{ cursor: clickable ? "pointer" : "default" }}
                role={clickable ? "button" : undefined} aria-label={`${item.kind}: ${item.name}`} aria-disabled={dim || undefined}
                onClick={() => click(item)}>
                <title>{[item.tooltip || item.name, reason].filter(Boolean).join(" — ")}</title>
                <Shape kind={item.kind} w={NODE_W} h={NODE_H} dim={dim} />
                <text x={14} y={14} fontSize={10} fill="var(--color-accent)" fontWeight={700}>{KINDS[item.kind]?.mark ?? "?"}</text>
                {lines.map((t, i) => (
                  <text key={i} x={NODE_W / 2} y={NODE_H / 2 + 4 + (i - (lines.length - 1) / 2) * 14} textAnchor="middle" fontSize={12} fill="var(--color-ink)">{t}</text>
                ))}
              </g>
            );
          })}
        </svg>
      </div>
      <div className="flex shrink-0 flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-2" aria-label="범례">
        {Object.entries(KINDS).map(([k, v]) => <span key={k}><b className="text-accent">{v.mark}</b> {k}</span>)}
      </div>
    </div>
  );
}
