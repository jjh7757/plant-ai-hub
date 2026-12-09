import { useState } from "react";
import { BigButton } from "./BigButton";
import { usePop } from "./context";
import type { PopTerminal, PopWorker } from "./api";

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

/** POP 메인 머리 띠. 버튼 세 개는 지금 자리만 있고, 눌렀을 때 열 창은 registerPopDialog로 끼운다. */
export function PopHeader({ worker }: { worker: PopWorker }) {
  const { terminal, openDialog, openPinChange, logout } = usePop();
  const [menu, setMenu] = useState(false);
  const canLot = worker.funcs.includes("TR.POP.LOOKUP");
  const btn = "min-h-12 px-4 text-lg";
  return (
    <PopHeaderBase terminal={terminal}>
      <BigButton tone="neutral" className={btn} onClick={() => openDialog("P03-09")}>자재식별</BigButton>
      {canLot && <BigButton tone="neutral" className={btn} onClick={() => openDialog("P06-01")}>LOT-추적</BigButton>}
      <BigButton tone="neutral" className={btn} onClick={() => openDialog("P03-05")}>관리자호출</BigButton>
      <BigButton tone="ghost" className={`${btn} text-white active:bg-slate-600`} onClick={() => openDialog("NOTICE_LIST")}>
        알림 {terminal.notice.unread}
        {terminal.notice.latest ? <span className="ml-2 hidden max-w-60 truncate text-base font-normal text-slate-200 xl:inline-block align-bottom">{terminal.notice.latest}</span> : null}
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
