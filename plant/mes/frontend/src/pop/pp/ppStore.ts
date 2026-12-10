// POP 메인의 상태를 한곳에 둔다. 창(P03-02~05·11)은 PopApp 아래에서 PopMain과 같은 층에 그려지므로 React 컨텍스트로는 못 나눈다.
// 그래서 모듈 안의 작은 저장소(useSyncExternalStore)를 쓴다. PopMain이 `GET main`을 읽어 여기에 넣고, 패널·탭·창이 같은 값을 본다.
import { useRef, useSyncExternalStore } from "react";
import type { MainResp } from "./ppApi";

/** 시작 전 "시작할 작업자" 준비 목록의 한 사람 (5.4절). 다른 반 작업자는 사번만 안다 */
export interface ReadyWorker { worker_seq?: number; emp_no: string; name: string; role?: string }

interface State {
  main: MainResp | null;
  /** 첫 읽기가 끝나기 전·실패했을 때의 안내 */
  error: string;
  /** 시작 전 준비 목록. 작업지시가 바뀌면 비운다 */
  ready: ReadyWorker[];
  readyWo: number | null;
  /** 마지막 메인 읽기가 타이머(주기적 읽기)가 일으킨 것이었는지. 패널이 자기 API를 다시 부를 때 `{poll}`로 넘긴다(01 7.5절) */
  lastReloadWasPoll: boolean;
  /** 메인을 읽어 넣을 때마다 1씩 오른다(패널이 "새 읽기 때문에 다시 읽는지" 가리는 데 쓴다) */
  reloadSeq: number;
}

let state: State = { main: null, error: "", ready: [], readyWo: null, lastReloadWasPoll: false, reloadSeq: 0 };
const listeners = new Set<() => void>();
const emit = () => { state = { ...state }; listeners.forEach((l) => l()); };

export const getPpState = () => state;
export const subscribePp = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l); }; };
export const usePpState = () => useSyncExternalStore(subscribePp, getPpState, getPpState);
export const usePpMain = () => usePpState().main;

/** `poll`: 이 읽기가 타이머가 부른 주기적 읽기였는지(처리 뒤·창 닫힘 뒤 읽기는 false) */
export function setMainState(main: MainResp | null, error = "", poll = false) {
  state.main = main;
  state.error = error;
  state.lastReloadWasPoll = poll;
  state.reloadSeq += 1;
  // 고른 작업지시가 바뀌면 준비 목록을 비운다
  const wo = main?.selected?.wo.wo_seq ?? null;
  if (wo !== state.readyWo) { state.ready = []; state.readyWo = wo; }
  emit();
}
export function setReady(ready: ReadyWorker[]) { state.ready = ready; emit(); }
export function resetPp() { state = { main: null, error: "", ready: [], readyWo: null, lastReloadWasPoll: false, reloadSeq: 0 }; emit(); }

/**
 * 패널의 효과가 돌 때 "이번 다시 읽기를 일으킨 게 타이머인가"를 가린다. 순수 함수.
 * 마지막으로 본 이후 새 메인 읽기가 있었고 그것이 주기적 읽기였을 때만 true. 처음 마운트나 사용자가 바꾼 값(범위·작업지시) 때문이면 false.
 */
export function pollFor(seenSeq: number, st: { reloadSeq: number; lastReloadWasPoll: boolean }): { poll: boolean; seq: number } {
  return { poll: st.reloadSeq !== seenSeq && st.lastReloadWasPoll, seq: st.reloadSeq };
}
/** 패널 컴포넌트용: 부를 때마다 "이번 호출이 타이머 읽기 뒤인지"를 돌려준다. 효과 안에서 `load(poll())`로 쓴다 */
export function useMainPoll(): () => boolean {
  const seen = useRef<number>(state.reloadSeq);
  return () => { const r = pollFor(seen.current, state); seen.current = r.seq; return r.poll; };
}

// ---------------------------------------------------------------- 다시 읽기

let reloader: ((wo?: number | null) => Promise<void>) | null = null;
export const registerReloader = (fn: ((wo?: number | null) => Promise<void>) | null) => { reloader = fn; };
/** `GET main`을 다시 읽는다. 처리(시작·종료·정지·투입 …) 뒤에 부른다. PopMain이 없으면 아무것도 안 한다 */
export const reloadMain = (wo?: number | null) => (reloader ? reloader(wo) : Promise.resolve());

// ---------------------------------------------------------------- 용접 패널이 고른 이음 (작업지시별)
// [부적합관리]가 대상으로 넘긴다. 패널이 이미 가진 값만 알린다. 누를 때 읽으므로 구독은 없다.
export interface PickedJoint { joint_seq: number; joint_no: string; defect_rev: number }
const pickedJoints = new Map<number, PickedJoint>();
export const setPickedJoint = (woSeq: number, j: PickedJoint) => { pickedJoints.set(woSeq, j); };
export const clearPickedJoint = (woSeq: number) => { pickedJoints.delete(woSeq); };
export const getPickedJoint = (woSeq: number | null | undefined): PickedJoint | null => (woSeq ? pickedJoints.get(woSeq) ?? null : null);
