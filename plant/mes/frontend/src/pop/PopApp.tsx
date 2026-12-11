// POP 상태 흐름: 단말 미등록 → P01-01 → P01-02 → (임시 PIN이면 P01-03) → POP 메인.
// 단말 상태는 서버가 정한다: GET /terminal 이 401 term_unknown(미등록)·403 term_stopped(정지)·200(등록).
import { useCallback, useEffect, useMemo, useState } from "react";
import { syncServerToday } from "@plant/ui";
import { BigButton } from "./BigButton";
import { Modal } from "./Modal";
import { PinChange } from "./PinChange";
import { PopMain } from "./PopMain";
import { TerminalStart } from "./TerminalStart";
import { WorkerLogin } from "./WorkerLogin";
import { DocViewer, type DocViewerContext } from "./DocViewer";
import { PopContext, type PopContextValue } from "./context";
import { PopApiError, onPopUnauthorized, popGet, popPost, type PopTerminal } from "./api";
import { getPopDialog } from "./panels";
import { useIdleLogout } from "./useIdleLogout";
import { NoticeList } from "./NoticeList";
import { PinUnlock } from "./PinUnlock";

/** 01이 틀 안에 직접 둔 창: 문서 뷰어, 반장의 PIN 잠금 해제, 작업반 알림 목록 */
const BUILTIN_DIALOGS = new Set(["P01-04", "PIN_UNLOCK", "NOTICE_LIST"]);

type Phase =
  | { kind: "loading" }
  | { kind: "unregistered"; companyName: string }
  | { kind: "stopped"; companyName: string; crewCd?: string }
  | { kind: "error"; message: string }
  | { kind: "ready"; terminal: PopTerminal };

export function PopApp() {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const [dialog, setDialog] = useState<{ id: string; ctx?: Record<string, unknown> } | null>(null);
  const [pinOpen, setPinOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const terminal = await popGet<PopTerminal>("/terminal");
      syncServerToday(terminal.server_today); // 화면의 "오늘"·"지금"을 서버 날짜에 맞춘다
      setPhase({ kind: "ready", terminal });
    } catch (e) {
      if (e instanceof PopApiError) {
        const company = String(e.extra.company_name ?? "");
        if (e.code === "term_unknown") { setPhase({ kind: "unregistered", companyName: company }); return; }
        if (e.code === "term_stopped") { setPhase({ kind: "stopped", companyName: company, crewCd: e.extra.crew_cd as string | undefined }); return; }
        setPhase({ kind: "error", message: e.message });
      } else setPhase({ kind: "error", message: "서버에 연결하지 못했습니다." });
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // 어느 호출이든 단말 키가 없어졌거나 세션이 끝났으면 상태를 다시 읽어 맞는 화면으로 보낸다
  useEffect(() => {
    onPopUnauthorized(() => { setDialog(null); setPinOpen(false); void load(); });
    return () => onPopUnauthorized(null);
  }, [load]);

  // 창이 닫힐 때 POP 메인(03)이 `GET main`을 다시 읽도록 알린다
  useEffect(() => { if (dialog === null) window.dispatchEvent(new Event("pop:dialog-closed")); }, [dialog]);

  const terminal = phase.kind === "ready" ? phase.terminal : null;
  const worker = terminal?.worker ?? null;

  const logout = useCallback(async (reason?: string) => {
    try { await popPost("/auth/logout", { reason: reason ?? "manual" }); } catch { /* 세션이 이미 끝났어도 로그인 화면으로 간다 */ }
    setDialog(null); setPinOpen(false);
    await load();
  }, [load]);

  // 무입력 자동 로그아웃: 서버가 준 분 값. 로그인한 동안만 돈다. 열린 작업은 그대로다(01 7.5절).
  useIdleLogout(terminal?.idle_logout_min ?? 0, () => void logout("idle"), !!worker);

  const ctxValue = useMemo<PopContextValue | null>(() => {
    if (!terminal || !worker) return null;
    return {
      terminal, worker, refresh: load, logout,
      openDialog: (id, ctx) => setDialog({ id, ctx }),
      closeDialog: () => setDialog(null),
      openPinChange: () => setPinOpen(true),
    };
  }, [terminal, worker, load, logout]);

  if (phase.kind === "loading") return <div className="flex h-full items-center justify-center text-2xl text-slate-500">불러오는 중입니다.</div>;
  if (phase.kind === "error") {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4">
        <div role="alert" className="text-2xl text-red-700">{phase.message}</div>
        <BigButton tone="primary" onClick={() => void load()}>다시 시도</BigButton>
      </div>
    );
  }
  if (phase.kind === "unregistered") return <TerminalStart companyName={phase.companyName} onEnrolled={() => void load()} />;
  if (phase.kind === "stopped") return <TerminalStart companyName={phase.companyName} stopped={{ crewCd: phase.crewCd }} onEnrolled={() => void load()} />;

  if (!worker || !ctxValue) return <WorkerLogin terminal={phase.terminal} onLoggedIn={() => void load()} />;
  // 임시 PIN이면 P01-03을 강제로 연다
  if (worker.must_change_pin) return <PinChange forced onDone={() => void load()} />;

  const Dlg = dialog ? getPopDialog(dialog.id) : undefined;
  return (
    <PopContext.Provider value={ctxValue}>
      <PopMain />
      {pinOpen && (
        <div className="fixed inset-0 z-50 bg-slate-100">
          <PinChange onDone={() => setPinOpen(false)} onCancel={() => setPinOpen(false)} />
        </div>
      )}
      {dialog && Dlg && <Dlg ctx={dialog.ctx} onClose={() => setDialog(null)} />}
      {dialog && !Dlg && dialog.id === "P01-04" && <DocViewer ctx={(dialog.ctx ?? {}) as DocViewerContext} onClose={() => setDialog(null)} />}
      {dialog && !Dlg && dialog.id === "PIN_UNLOCK" && <PinUnlock onClose={() => setDialog(null)} />}
      {dialog && !Dlg && dialog.id === "NOTICE_LIST" && <NoticeList onClose={() => { setDialog(null); void load(); }} />}
      {dialog && !Dlg && !BUILTIN_DIALOGS.has(dialog.id) && <Modal title="준비 중" onClose={() => setDialog(null)}>이 화면은 아직 연결되지 않았습니다. ({dialog.id})</Modal>}
    </PopContext.Provider>
  );
}


