// POP 메인 틀 (개요 3.2절, 03 5.1절). `GET /api/v1/pop/pp/main`을 읽어 한곳(pp/ppStore)에 두고, 패널·탭·창이 같은 상태를 본다.
// 위 패널 줄 ①~④, ⑤ 생산품목, ⑥ 작업조건·⑦ 품질검사 슬롯, 아래 탭. 내용은 registerPopPanel·registerPopTab으로 끼운 부품이 그린다.
// 다시 읽는 때: 처음, pp.refresh_sec(서버가 준 30초)마다, 처리 뒤(reloadMain), 창이 닫힐 때(PopApp이 보내는 `pop:dialog-closed`).
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { BigButton } from "./BigButton";
import { PopHeader } from "./PopHeader";
import { PopApiError } from "./api";
import { usePop } from "./context";
import { getPopPanel, getPopTab, type PopPanelCtx } from "./panels";
import { getMain, selectWo } from "./pp/ppApi";
import { callLabel } from "./pp/logic";
import { SlotPanel } from "./pp/SlotPanel";
import { getPpState, registerReloader, resetPp, setMainState, usePpState } from "./pp/ppStore";

const TABS = [
  { id: "P03-06", label: "실적등록" },
  { id: "P03-07", label: "자재투입" },
  { id: "P03-08", label: "작업이력" },
] as const;

function Slot({ title, children, className = "" }: { title: string; children: ReactNode; className?: string }) {
  return (
    <section className={`flex min-h-0 flex-col overflow-hidden rounded-lg border border-slate-300 bg-white ${className}`}>
      <div className="bg-slate-100 px-3 py-1 text-base font-bold text-slate-700">{title}</div>
      <div className="min-h-0 flex-1 overflow-auto p-3 text-lg">{children}</div>
    </section>
  );
}

const Empty = ({ children }: { children: ReactNode }) => <div className="text-slate-400">{children}</div>;

export function PopMain() {
  const { terminal, worker, refresh } = usePop();
  const { main, error } = usePpState();
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("P03-06");
  const last = useRef<number | null | undefined>(undefined);

  const load = useCallback(async (wo?: number | null, poll = false) => {
    try {
      last.current = wo;
      setMainState(await getMain(wo, poll), "", poll);
    } catch (e) {
      if (e instanceof PopApiError && e.code === "pin_change_required") { void refresh(); return; }
      // 401·term_stopped는 api.ts가 앱 맨 위로 알린다. 그 밖의 오류는 마지막으로 읽은 화면을 두고 안내만 한다.
      setMainState(getPpState().main, e instanceof PopApiError ? e.message : "서버에 연결하지 못했습니다.", poll);
    }
  }, [refresh]);

  // 처리 뒤 다시 읽기를 다른 부품에 열어 준다
  useEffect(() => {
    registerReloader((wo) => load(wo));
    void load();
    return () => { registerReloader(null); resetPp(); };
  }, [load]);

  // 일정 간격과 창이 닫힐 때
  const sec = main?.refresh_sec ?? 30;
  useEffect(() => {
    const t = setInterval(() => void load(undefined, true), Math.max(5, sec) * 1000);  // 주기적 읽기: 입력으로 세지 않는다
    const onClosed = () => void load();
    window.addEventListener("pop:dialog-closed", onClosed);
    return () => { clearInterval(t); window.removeEventListener("pop:dialog-closed", onClosed); };
  }, [load, sec]);

  // 틀이 패널에 주는 것(03 5.2절)
  const sel = main?.selected ?? null;
  const ctx: PopPanelCtx = {
    plant_seq: terminal.plant.plant_seq,
    crew_seq: terminal.crew.crew_seq,
    term_seq: terminal.term.term_seq,
    worker_seq: worker.worker_seq,
    wo: sel?.wo,
    result: sel?.result ?? null,
    work_date: main?.shift.work_date,
    shift_kind: main?.shift.kind,
    now: main?.head.now,
  };

  const slot = (cd: string, fallback: ReactNode) => {
    const C = getPopPanel(cd);
    return C ? <C ctx={ctx} /> : fallback;
  };
  const cdOf = (slotName: string) => { const p = sel?.panels.find((x) => x.slot_name === slotName); return p ? ` — ${p.panel_cd}` : ""; };
  const TabBody = getPopTab(tab)?.component;
  const badge = (id: string) => {
    if (!main) return "";
    if (id === "P03-07" && main.tabs.inputs.count > 0) return ` (${main.tabs.inputs.count})`;
    if (id === "P03-08" && main.tabs.history.today_events > 0) return ` (${main.tabs.history.today_events})`;
    return "";
  };

  return (
    <div className="flex h-full flex-col">
      <PopHeader
        worker={worker}
        notice={main?.head.notice}
        call={{ label: callLabel(main?.head.calls), blink: !!main?.head.call_blink, answerCount: main?.head.answer_count ?? 0 }}
        myOpen={main?.head.my_open}
        crewOpenSeqs={main?.open_cards.map((c) => c.result_seq)}
        onPickOpen={(wo) => { void selectWo(wo).then(() => load(wo)).catch((e) => setMainState(getPpState().main, e instanceof PopApiError ? e.message : "작업지시를 고르지 못했습니다.", false)); }}
      />
      {error && (
        <div role="alert" className="flex items-center gap-3 bg-red-100 px-4 py-1 text-lg text-red-800">
          {error}<BigButton tone="neutral" className="min-h-10 py-0" onClick={() => void load(last.current)}>다시 읽기</BigButton>
        </div>
      )}

      {/* 가운데 줄(⑤ + ⑥⑦)은 ⑥⑦ 패널이 최소 22rem을 갖는다. 화면이 낮으면(1280x800 태블릿) 메인 전체가 세로로 스크롤된다.
          앞서는 가운데 줄이 14rem으로 눌려 ⑤가 다 차지하고 ⑥⑦의 높이가 0이 됐다(2026-12-09 띄워 본 확인). */}
      <main className="grid min-h-0 flex-1 grid-rows-[auto_1fr_auto] gap-2 overflow-auto p-2">
        <div className="grid grid-cols-4 gap-2">
          <Slot title="① 작업반">{slot("PP_CREW", <Empty>{terminal.crew.name}</Empty>)}</Slot>
          <Slot title="② 조업시간">{slot("PP_SHIFT", <Empty>{terminal.shift ? terminal.shift.kind : "-"}</Empty>)}</Slot>
          <Slot title="③ 작업자">{slot("PP_WORKERS", <Empty>{worker.name}</Empty>)}</Slot>
          <Slot title="④ 열린 작업" className="max-h-44">{slot("PP_OPEN", <Empty>열린 작업이 없습니다.</Empty>)}</Slot>
        </div>

        <div className="grid grid-rows-[auto_minmax(22rem,1fr)] gap-2">
          <Slot title="⑤ 생산품목" className="max-h-64">{slot("PP_ITEM", <Empty>생산품목을 고르세요.</Empty>)}</Slot>
          <div className="grid min-h-0 grid-cols-2 gap-2">
            <Slot title={`⑥ 작업조건${cdOf("작업조건")}`}><SlotPanel slot="작업조건" ctx={ctx} /></Slot>
            <Slot title={`⑦ 품질검사${cdOf("품질검사")}`}><SlotPanel slot="품질검사" ctx={ctx} /></Slot>
          </div>
        </div>

        <div>
          <div className="flex gap-1">
            {TABS.map((t) => (
              <BigButton key={t.id} tone={t.id === tab ? "primary" : "neutral"} className="rounded-b-none" onClick={() => setTab(t.id)}>{t.label}{badge(t.id)}</BigButton>
            ))}
          </div>
          <div className="h-80 overflow-auto rounded-b-lg rounded-tr-lg border border-slate-300 bg-white p-3 text-lg">
            {TabBody ? <TabBody ctx={ctx} /> : <Empty>{TABS.find((t) => t.id === tab)!.label} 화면은 준비 중입니다.</Empty>}
          </div>
        </div>
      </main>
    </div>
  );
}

