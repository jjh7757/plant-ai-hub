import { useState } from "react";
import { BigButton } from "./BigButton";
import { usePop } from "./context";
import type { PopTerminal, PopWorker } from "./api";
import type { OpenCard } from "./pp/ppApi";
import { openCardLine } from "./pp/logic";

/** 로그인 전 화면(P01-02)과 POP 메인이 같이 쓰는 머리 띠 한 줄: 공장 · 작업반 · 단말 · 오늘 (개요 3.2절) */
export function PopHeaderBase({ terminal, children }: { terminal: PopTerminal; children?: React.ReactNode }) {
  const expire = terminal.term.key_expire_days;
  return (
    <header className="flex flex-wrap items-center gap-x-5 gap-y-1 bg-slate-800 px-4 py-2 text-lg text-white">
      <span>공장 <b>{terminal.plant.name}</b></span>
      <span>작업반 <b>{terminal.crew.name}</b></span>
      <span>단말 <b>{terminal.term.term_no}</b></span>
      <span>{terminal.today}({terminal.weekday})</span>
      {typeof expire === "number" && expire <= 30 && (
        <span className="rounded bg-amber-500 px-2 text-slate-900">단말 등록 만료 D-{expire}, 관리자에게 알리세요</span>
      )}
      <span className="ml-auto flex items-center gap-3">{children}</span>
    </header>
  );
}

/** 머리 띠 버튼의 03 상태: 열린 호출이 있으면 [관리자호출]이 깜박이고 상태를 보인다(03 5.1절). 알림 수는 `GET main`이 더 자주 갱신한다. */
export interface PopHeaderExtra {
  notice?: { unread: number; latest: string | null | undefined };
  call?: { label: string; blink: boolean; answerCount?: number };
  /** 내가 든 열린 작업(03 7.3절 — 다른 사람이 넣어 두었거나 다른 단말에서 시작한 것). `GET main`의 `head.my_open` */
  myOpen?: OpenCard[];
  /** 이 작업반의 열린 작업 실적번호(`open_cards`). 여기에 없는 것은 다른 작업반 단말의 작업이라 고르지 않고 보이기만 한다 */
  crewOpenSeqs?: number[];
  onPickOpen?: (woSeq: number) => void;
}

/** 머리 띠의 [내 열린 작업 n]: 눌러 목록을 펴고 같은 작업반의 것은 그 작업지시를 고른다 */
function MyOpenButton({ cards, crewSeqs, onPick }: { cards: OpenCard[]; crewSeqs: number[]; onPick?: (woSeq: number) => void }) {
  const [open, setOpen] = useState(false);
  if (cards.length === 0) return null;
  return (
    <div className="relative">
      <BigButton tone="ghost" className="min-h-12 px-4 text-lg text-white active:bg-slate-600" onClick={() => setOpen((v) => !v)}>내가 든 열린 작업 {cards.length} ▾</BigButton>
      {open && (
        <div className="absolute right-0 top-full z-40 mt-1 flex w-80 flex-col gap-1 rounded-lg bg-white p-2 text-base text-slate-800 shadow-xl" role="list" aria-label="내가 든 열린 작업">
          {cards.map((c) => {
            const here = crewSeqs.includes(c.result_seq);
            return (
              <button
                key={c.result_seq}
                type="button"
                role="listitem"
                disabled={!here}
                onClick={() => { setOpen(false); onPick?.(c.wo_seq); }}
                className="rounded border border-slate-300 px-2 py-1 text-left disabled:bg-slate-100 disabled:text-slate-500"
              >
                <div>{openCardLine(c)}</div>
                <div className="text-sm text-slate-500">{c.term_no ?? ""}{here ? "" : " · 다른 작업반 단말의 작업(여기서는 볼 수만 있습니다)"}</div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** POP 메인 머리 띠. 눌렀을 때 여는 창은 registerPopDialog로 끼운다. */
export function PopHeader({ worker, notice, call, myOpen, crewOpenSeqs, onPickOpen }: { worker: PopWorker } & PopHeaderExtra) {
  const { terminal, openDialog, openPinChange, logout } = usePop();
  const [menu, setMenu] = useState(false);
  const canLot = worker.funcs.includes("TR.POP.LOOKUP");
  const btn = "min-h-12 px-4 text-lg";
  return (
    <PopHeaderBase terminal={terminal}>
      <MyOpenButton cards={myOpen ?? []} crewSeqs={crewOpenSeqs ?? []} onPick={onPickOpen} />
      <BigButton tone="neutral" className={btn} onClick={() => openDialog("P03-09")}>자재식별</BigButton>
      {canLot && <BigButton tone="neutral" className={btn} onClick={() => openDialog("P06-01")}>LOT-추적</BigButton>}
      <BigButton tone={call?.blink ? "danger" : "neutral"} className={`${btn} ${call?.blink ? "animate-pulse" : ""}`} onClick={() => openDialog("P03-05")}>
        관리자호출{call?.label ? ` · ${call.label}` : ""}{call?.answerCount ? ` (응답 ${call.answerCount})` : ""}
      </BigButton>
      <BigButton tone="ghost" className={`${btn} text-white active:bg-slate-600`} onClick={() => openDialog("NOTICE_LIST")}>
        알림 {(notice ?? terminal.notice).unread}
        {(notice ?? terminal.notice).latest ? <span className="ml-2 hidden max-w-60 truncate text-base font-normal text-slate-200 xl:inline-block align-bottom">{(notice ?? terminal.notice).latest}</span> : null}
      </BigButton>
      <div className="relative">
        <BigButton tone="ghost" className={`${btn} text-white active:bg-slate-600`} onClick={() => setMenu((v) => !v)}>{worker.name} ▾</BigButton>
        {menu && (
          <div className="absolute right-0 top-full z-40 mt-1 flex w-48 flex-col gap-1 rounded-lg bg-white p-2 text-slate-800 shadow-xl">
            <BigButton onClick={() => { setMenu(false); openPinChange(); }}>PIN 변경</BigButton>
            {worker.funcs.includes("POP.PIN.UNLOCK") && (
              <BigButton onClick={() => { setMenu(false); openDialog("PIN_UNLOCK"); }}>PIN 잠금 해제</BigButton>
            )}
            <BigButton tone="danger" onClick={() => { setMenu(false); void logout("manual"); }}>로그아웃</BigButton>
          </div>
        )}
      </div>
    </PopHeaderBase>
  );
}
