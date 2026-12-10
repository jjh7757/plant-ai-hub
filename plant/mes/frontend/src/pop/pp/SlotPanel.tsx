// ⑥ 작업조건·⑦ 품질검사 슬롯 (03 5.1·5.2절). `GET main`이 준 패널코드로 등록된 패널 컴포넌트를 찾아 그린다.
// 패널이 틀에 돌려주는 `state`(can_save·block_codes·messages·progress …)는 서버가 이미 모아 `selected.panels[].state`로 준다.
// 등록된 컴포넌트가 없으면 "준비 중" 자리표시와 `messages`·`progress`만 보인다.
import { BigButton } from "../BigButton";
import { usePop } from "../context";
import { getPopPanel, type PopPanelCtx, type PopPanelProps } from "../panels";
import { panelMessages, panelOf, progressText } from "./logic";
import { reloadMain, usePpMain } from "./ppStore";

const FRAME_TEXT: Record<string, string> = {
  PP_NO_OPEN: "작업을 시작한 뒤에 기록할 수 있습니다.",
  PP_PAUSED: "작업 정지 중에는 기록할 수 없습니다.",
  PP_CANNOT_START: "이 작업지시는 지금 시작할 수 없어 기록할 수 없습니다.",
};

export function SlotPanel({ slot, ctx }: { slot: "작업조건" | "품질검사"; ctx: PopPanelCtx }) {
  const m = usePpMain();
  const { openDialog } = usePop();
  const sel = m?.selected;
  if (!m) return <div className="text-slate-400">불러오는 중…</div>;
  if (!sel) return <div className="text-slate-400">생산품목을 고르세요.</div>;

  const p = panelOf(sel.panels, slot);
  if (!p) {
    if (slot === "품질검사") return <div className="text-slate-400">이 공정에는 품질검사 패널이 없습니다.</div>;
    return (
      <div className="space-y-2">
        <div className="text-lg">이 공정은 작업표준서를 보고 작업합니다.</div>
        <BigButton onClick={() => openDialog("P01-04", { item: sel.wo.item_no ?? undefined, proc: sel.wo.proc_cd ?? undefined, wc: m.crew?.wc_cd ?? undefined, kind: "작업표준서", ctx: sel.wo.erp_wo_no })}>작업표준서</BigButton>
      </div>
    );
  }

  const Comp = getPopPanel(p.panel_cd);
  const msgs = panelMessages(p.state);
  const frame = p.state?.frame_block ? FRAME_TEXT[p.state.frame_block] ?? "" : "";
  const reload = () => { void reloadMain(); };

  if (!Comp) {
    return (
      <div className="space-y-2">
        <div className="rounded border border-dashed border-slate-400 bg-slate-50 p-3 text-lg text-slate-600">
          {p.notice ?? `패널 준비 중(${p.panel_cd})`}
        </div>
        {p.state?.progress && <div className="font-semibold text-sky-800">{progressText(p.state.progress)}</div>}
        {msgs.map((t) => <div key={t} className="text-base text-amber-800">{t}</div>)}
      </div>
    );
  }
  const props: PopPanelProps = {
    ctx,
    wo: sel.wo as unknown as PopPanelProps["wo"],
    result: sel.result as unknown as PopPanelProps["result"],
    state: p.state as unknown as PopPanelProps["state"],
    onChanged: reload,
    reload,
  };
  return (
    <div className="space-y-2">
      {frame && <div className="rounded bg-amber-50 px-2 py-1 text-base text-amber-800">{frame}</div>}
      <Comp {...props} />
    </div>
  );
}
