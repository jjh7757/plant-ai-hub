// 조사 화면의 조치: 요청하고 결과가 나올 때까지 묻기, 글로 적기.
import type { ActionBoard, ActionKind, ActionRow } from "../api";

const END = (a: ActionRow) => a.state === "성공" || a.state === "실패";

/** 종류별 성질. undo: 해제가 있나, timed: 막는 시간이 있나, startOff: 처음에 고르지 않나, sure: 누르기 전에 한 번 더 묻나, sec: 기다리는 시간(초). */
export const KIND: Record<ActionKind, { undo: boolean; timed: boolean; startOff: boolean; sure: boolean; sec: number }> = {
  계정잠금: { undo: true, timed: false, startOff: false, sure: false, sec: 60 },
  주소차단: { undo: true, timed: true, startOff: false, sure: false, sec: 60 },
  서버분리: { undo: true, timed: true, startOff: true, sure: false, sec: 60 },
  서비스재시작: { undo: false, timed: false, startOff: false, sure: false, sec: 60 },
  로그백업: { undo: false, timed: false, startOff: false, sure: false, sec: 180 },
  파일정리: { undo: false, timed: false, startOff: true, sure: true, sec: 60 },
};

/** 처음에 고르지 않을 조치: 업무가 멈추거나 되돌릴 수 없는 것. 누른 뒤 한 번 더 묻는 조치가 하나뿐이면 골라 둔다(버튼만 누르면 된다). */
export const startOff = <T extends { kind: ActionKind }>(acts: T[]): T[] => acts.filter((a) => KIND[a.kind].startOff && !(acts.length === 1 && KIND[a.kind].sure));

/** 요청을 보내고 끝날 때까지 1초마다 묻는다. 정해 둔 시간(기본 60초)이 지나면 그때의 상태 그대로 돌려준다(끝났다고 하지 않는다). */
export async function runAction(send: () => Promise<ActionRow>, read: (seq: number) => Promise<ActionRow>, onSlow: () => void,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)), seconds = 60): Promise<ActionRow> {
  let a = await send();
  for (let i = 0; i < seconds && !END(a); i++) {
    if (i === 5) onSlow();
    await sleep(1000);
    a = await read(a.action_seq);
  }
  return a;
}

export function left(sec: number): string {
  const m = Math.max(1, Math.ceil(sec / 60)), h = Math.floor(m / 60);
  return h ? `${h}시간${m % 60 ? ` ${m % 60}분` : ""}` : `${m}분`;
}

/** 로그 사용률이 이 값 밑이면 백업할 일이 없다. */
export const LOG_OK = 80;
const size = (mb: number) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)}GB` : `${Math.round(mb)}MB`);

/** 용량 조치(로그백업, 파일정리)에 대한 장비의 지금 값. missing: 장비 목록에 대상이 없다, normal: 할 일이 끝났다, wait: 지금 눌러도 소용없는 까닭(풀리면 누를 수 있다), now: 설명에 덧붙일 글. 다른 조치는 null. */
export function capacity(kind: ActionKind, target: string, d: ActionBoard["device"]): { missing: boolean; normal: string; now: string; effect?: string; wait?: string } | null {
  if (kind === "로그백업") {
    if (!d.db_logs) return { missing: false, normal: "", now: "" };
    const x = d.db_logs.find((l) => l.name === target);
    if (!x) return { missing: true, normal: "", now: "" };
    return x.used_pct < LOG_OK ? { missing: false, normal: `로그 사용률이 ${x.used_pct}%로 정상입니다.`, now: "" }
      : x.wait === "ACTIVE_TRANSACTION" ? { missing: false, normal: "", now: "", wait: `지금 로그 사용률은 ${x.used_pct}%입니다. 끝나지 않은 작업이 로그를 붙잡고 있어 백업해도 비워지지 않습니다. 작업이 끝나면 여기에서 실행할 수 있습니다.` }
      : { missing: false, normal: "", now: `지금 로그 사용률은 ${x.used_pct}%입니다.` };
  }
  if (kind === "파일정리") {
    if (!d.folders) return { missing: false, normal: "", now: "" };
    const x = d.folders.find((f) => f.name === target);
    if (!x) return { missing: true, normal: "", now: "" };
    return x.old_files <= 0 ? { missing: false, normal: `보관 기간 ${x.keep_days}일이 지난 파일이 없습니다.`, now: "" }
      : { missing: false, normal: "", now: "", effect: `보관 기간 ${x.keep_days}일이 지난 파일 ${x.old_files}개(${size(x.old_mb)})를 지웁니다. 되돌릴 수 없습니다.` };
  }
  return null;
}

/** 마지막으로 누른 사람과 결과. 성공하면 조치 서버가 남긴 문장을 잇는다. */
export function actionState(a: ActionRow): string {
  const m = /^\d{4}-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(a.done_at ?? a.requested_at);
  const when = m ? `${Number(m[1])}월 ${Number(m[2])}일 ${m[3]}` : "", what = a.op === "해제" ? "해제" : "실행";
  if (a.state === "성공") return `${a.by} 님이 ${when}에 ${what}했습니다.${a.message ? ` ${a.message}` : ""}`;
  return a.state === "실패" ? `${when}에 ${what}하지 못했습니다.${a.message ? ` ${a.message}` : ""}` : `${a.by} 님이 ${when}에 요청했고 아직 ${what} 중입니다.`;
}
