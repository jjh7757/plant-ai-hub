// 조사 화면의 조치: 요청하고 결과가 나올 때까지 묻기, 글로 적기.
import type { ActionRow } from "../api";

const END = (a: ActionRow) => a.state === "성공" || a.state === "실패";

/** 요청을 보내고 끝날 때까지 1초마다 묻는다. 1분이 지나면 그때의 상태 그대로 돌려준다(끝났다고 하지 않는다). */
export async function runAction(send: () => Promise<ActionRow>, read: (seq: number) => Promise<ActionRow>, onSlow: () => void,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms))): Promise<ActionRow> {
  let a = await send();
  for (let i = 0; i < 60 && !END(a); i++) {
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

/** 마지막으로 누른 사람과 결과. */
export function actionState(a: ActionRow): string {
  const m = /^\d{4}-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(a.done_at ?? a.requested_at);
  const when = m ? `${Number(m[1])}월 ${Number(m[2])}일 ${m[3]}` : "", what = a.op === "해제" ? "해제" : "실행";
  if (a.state === "성공") return `${a.by} 님이 ${when}에 ${what}했습니다.`;
  return a.state === "실패" ? `${when}에 ${what}하지 못했습니다.${a.message ? ` ${a.message}` : ""}` : `${a.by} 님이 ${when}에 요청했고 아직 ${what} 중입니다.`;
}
