// POP 메인 틀 (개요 3.2절, 03 5.1절). 배치만 만든다. 패널 안 내용은 03·04·05가 registerPopPanel로 채운다.
import { useState, type ReactNode } from "react";
import { BigButton } from "./BigButton";
import { PopHeader } from "./PopHeader";
import { usePop } from "./context";
import { getPopPanel, getPopTab, type PopPanelCtx } from "./panels";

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
  const { terminal, worker } = usePop();
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("P03-06");

  // 틀이 패널에 주는 것(03 5.2절). wo·result 등은 03이 작업지시를 고르는 흐름을 만들 때 채운다.
  const ctx: PopPanelCtx = {
    plant_seq: terminal.plant.plant_seq,
    crew_seq: terminal.crew.crew_seq,
    term_seq: terminal.term.term_seq,
    worker_seq: worker.worker_seq,
  };

  // 위 패널 줄 ①~④와 ⑤: 03이 같은 이름으로 등록하면 그것이 그려진다. 등록 전에는 자리표시자.
  const slot = (cd: string, fallback: ReactNode) => {
    const C = getPopPanel(cd);
    return C ? <C ctx={ctx} /> : fallback;
  };
  const TabBody = getPopTab(tab)?.component;

  return (
    <div className="flex h-full flex-col">
      <PopHeader worker={worker} />

      <main className="grid min-h-0 flex-1 grid-rows-[auto_1fr_auto] gap-2 p-2">
        <div className="grid grid-cols-4 gap-2">
          <Slot title="① 작업반">{slot("PP_CREW", <Empty>{terminal.crew.name}</Empty>)}</Slot>
          <Slot title="② 조업시간">{slot("PP_SHIFT", <Empty>{terminal.shift ? terminal.shift.kind : "-"}</Empty>)}</Slot>
          <Slot title="③ 작업자">{slot("PP_WORKERS", <Empty>{worker.name}</Empty>)}</Slot>
          <Slot title="④ 열린 작업">{slot("PP_OPEN", <Empty>열린 작업이 없습니다.</Empty>)}</Slot>
        </div>

        <div className="grid min-h-0 grid-rows-[auto_1fr] gap-2">
          <Slot title="⑤ 생산품목">
            {slot("PP_ITEM", <Empty>생산품목을 고르세요.</Empty>)}
            <div className="mt-2 flex flex-wrap gap-2">
              {/* 버튼은 03이 동작을 붙인다. 지금은 자리만 있다. */}
              {["부적합관리", "작업정지", "작업표준서", "생산품목 선택"].map((l) => <BigButton key={l} disabled>{l}</BigButton>)}
            </div>
          </Slot>
          <div className="grid min-h-0 grid-cols-2 gap-2">
            <Slot title="⑥ 작업조건"><Empty>생산품목을 고르세요.</Empty></Slot>
            <Slot title="⑦ 품질검사"><Empty>생산품목을 고르세요.</Empty></Slot>
          </div>
        </div>

        <div>
          <div className="flex gap-1">
            {TABS.map((t) => (
              <BigButton key={t.id} tone={t.id === tab ? "primary" : "neutral"} className="rounded-b-none" onClick={() => setTab(t.id)}>{t.label}</BigButton>
            ))}
          </div>
          <div className="h-48 overflow-auto rounded-b-lg rounded-tr-lg border border-slate-300 bg-white p-3 text-lg">
            {TabBody ? <TabBody ctx={ctx} /> : <Empty>{TABS.find((t) => t.id === tab)!.label} 화면은 준비 중입니다.</Empty>}
          </div>
        </div>
      </main>
    </div>
  );
}
