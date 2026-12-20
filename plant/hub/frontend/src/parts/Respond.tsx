// 조사 화면 조치 계획의 1단계(바로 실행): 고른 것을 한 번에 실행하고 결과를 그 자리에 적는다(op/actions.py). 대상은 저장된 기록에서 허브가 채운다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { Link } from "react-router";
import type { ActionBoard, ActionKind, ActionRow, TodoAct } from "../api";
import { KIND, actionState, capacity, left, runAction, serviceUp, settled, startOff } from "../lib/actions";
import { actionNote } from "../lib/actionNotes";
import { please } from "../lib/polite";
import { Block, errText } from "./Parts";

const WORD: Record<ActionKind, { name: string; now: string; effect: string }> = {
  계정잠금: { name: "계정 잠금", now: "잠근 상태입니다.", effect: "새로 로그인하지 못하게 합니다." },
  주소차단: { name: "주소 차단", now: "차단하고 있습니다.", effect: "이 주소의 접속을 모두 막습니다. 열려 있는 접속도 멈춥니다." },
  서버분리: { name: "서버 분리", now: "분리한 상태입니다.", effect: "이 서버의 접속을 모두 막습니다. 업무도 멈춥니다." },
  서비스재시작: { name: "서비스 다시 시작", now: "", effect: "다시 시작한 뒤 응답하는지 확인합니다." },
  설정복구: { name: "설정 되돌리기", now: "", effect: "바뀌기 전 설정으로 되돌리고 다시 시작한 뒤 응답하는지 확인합니다." },
  로그백업: { name: "로그 백업 실행", now: "", effect: "로그를 백업해 빈 공간을 만듭니다." },
  파일정리: { name: "오래된 파일 정리", now: "", effect: "보관 기간이 지난 파일을 지웁니다. 되돌릴 수 없습니다." },
};
const HOURS: [number, string][] = [[60, "1시간"], [480, "8시간"], [1440, "24시간"]];
const timed = (k: ActionKind) => KIND[k].timed;
type Act = TodoAct & { notes: string[] };
const keyOf = (a: TodoAct) => a.kind + a.target;

export function Respond({ acts, personal, url, board, error, reload }: { acts: Act[]; personal: Set<string>; url: string; board: ActionBoard | null; error: string; reload: () => Promise<void> }) {
  const { confirm } = useDialogs();
  const [minutes, setMinutes] = useState(60);
  const [off, setOff] = useState<Set<string>>(() => new Set(startOff(acts, personal).map(keyOf)));
  const [busy, setBusy] = useState<Map<string, string>>(new Map());
  const [fail, setFail] = useState<Map<string, string>>(new Map());
  const say = (f: typeof setBusy, k: string, t?: string) => f((m) => { const n = new Map(m); if (t) n.set(k, t); else n.delete(k); return n; });
  const row = (a: Act) => {
    const now = board?.device.active.find((x) => x.kind === a.kind && x.target === a.target);
    const cap = board ? capacity(a.kind, a.target, board.device) : null;
    const up = (!!board && serviceUp(a, board.device)) || !!cap?.normal;
    const unknown = (a.kind === "서비스재시작" && !board?.device.services.some((s) => s.name === a.target)) || (a.kind === "설정복구" && !board?.device.configs?.some((c) => c.name === a.target));
    const no = !board ? "" : !board.device.can.includes(a.kind) || cap?.missing || unknown
      ? board.device.errors[0] ?? "이 조치를 할 장비가 연결되어 있지 않습니다." : "";
    return { a, k: keyOf(a), now, up, no, cap, last: board?.log.find((x) => x.kind === a.kind && x.target === a.target),
      other: up ? board?.elsewhere?.find((x) => x.kind === a.kind && x.target === a.target) : undefined };
  };
  const rows = acts.map(row), open = rows.filter((r) => !r.now && !r.up && !r.no && !r.cap?.wait), picked = open.filter((r) => !off.has(r.k));
  async function run(a: TodoAct, op: "적용" | "해제") {
    const k = keyOf(a);
    say(setFail, k);
    say(setBusy, k, "실행하고 있습니다.");
    try {
      const r = await runAction(() => post<ActionRow>(url, { kind: a.kind, op, target: a.target, minutes: op === "적용" && timed(a.kind) ? minutes : null }),
        (seq) => get<ActionRow>(`op/actions/${seq}`), () => say(setBusy, k, a.kind === "서비스재시작" || a.kind === "설정복구" ? "다시 시작되기를 기다리고 있습니다." : a.kind === "로그백업" ? "백업이 끝나기를 기다리고 있습니다." : "답을 기다리고 있습니다."),
        undefined, KIND[a.kind].sec);
      if (r.state !== "성공") say(setFail, k, r.state === "실패" ? r.message ?? "실행하지 못했습니다." : "실행기가 답하지 않습니다. 5분 안에 실행되지 않으면 이 요청은 버려집니다.");
    } catch (e) { say(setFail, k, errText(e)); } finally { say(setBusy, k); }
  }
  const go = async (xs: { a: TodoAct }[], op: "적용" | "해제") => {
    const sure = op === "적용" ? xs.filter((x) => KIND[x.a.kind].sure) : [];  // 되돌릴 수 없는 것은 누르기 전에 한 번 더 묻는다
    if (sure.length && !(await confirm(`${sure.map((x) => `${WORD[x.a.kind].name} ${x.a.target}`).join(", ")}\n지운 파일은 되돌릴 수 없습니다. 지울까요?`, { ok: "지우기", danger: true }))) return;
    await Promise.all(xs.map((x) => run(x.a, op))); await reload(); };
  const working = busy.size > 0, done = acts.filter((a) => settled(a, board)).length;
  return (
    <Block>
      {error && <div className="mb-2 text-danger" role="alert">{error}</div>}
      {done === acts.length ? <p className="acts-all" role="status">조치를 모두 마쳤습니다.</p> : done > 0 && <p className="acts-some" role="status">조치 {acts.length}개 가운데 {done}개를 마쳤습니다.</p>}
      <ul className="acts">{rows.map(({ a, k, now, up, no, cap, last, other }, i) => {
        const w = WORD[a.kind], free = !now && !up && !no && !cap?.wait, note = actionNote(a.kind);
        return (
          <li key={k}>
            <label>
              {free && <input type="checkbox" checked={!off.has(k)} disabled={working} onChange={() => setOff((s) => { const n = new Set(s); if (!n.delete(k)) n.add(k); return n; })} />}
              <span><span className="cs-no">1.{i + 1}</span><b>{w.name}</b> <span className="font-mono">{a.target}</span>{a.name && <span className="text-ink-2"> {a.name}</span>}</span>
            </label>
            {now && !busy.has(k) && <button className="btn btn-sm" disabled={working} onClick={() => void go([{ a }], "해제")}>해제</button>}
            <div className="acts-sub">
              {busy.has(k) ? <span role="status">{busy.get(k)}</span>
                : now ? <span className="text-ok">{w.now}{now.left_sec != null && ` ${left(now.left_sec)} 뒤에 자동으로 풀립니다.`}{now.hits > 0 && ` 지금까지 패킷 ${now.hits.toLocaleString()}개를 막았습니다.`}</span>
                : up ? <span className="text-ok">{cap?.normal || "정상으로 응답하고 있습니다."}</span> : no || cap?.wait || [cap?.effect ?? (a.kind === "서버분리" && personal.has(a.name) ? "이 컴퓨터의 접속을 모두 막습니다. 쓰는 사람의 업무도 멈춥니다." : w.effect), cap?.now, ...a.notes.map(please)].filter(Boolean).join(" ")}
              {fail.has(k) ? <div className="text-danger" role="alert">{fail.get(k)}</div> : !busy.has(k) && (last ? <div>{actionState(last)}</div> : other && <div>{actionState(other)} <Link className="link" to={`/investigations/${other.inv_seq}`}>{other.inv_seq}번 조사</Link>에서 처리했습니다.</div>)}
            </div>
            {note && (
              <div className="cs-notes">
                <div className="cs-note"><b>참고</b>{note.ref}</div>
                <div className="cs-note risk"><b>위험</b>{note.risk}</div>
              </div>
            )}
          </li>
        );
      })}</ul>
      {open.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button className="btn btn-primary" disabled={working || !board || picked.length === 0} onClick={() => void go(picked, "적용")}>{picked.length > 1 ? `선택한 ${picked.length}개 바로 실행` : "바로 실행"}</button>
          {open.some((r) => timed(r.a.kind)) && (
            <label className="flex items-center gap-2 text-[13px] whitespace-nowrap">막는 시간
              <select className="inp" value={minutes} disabled={working} onChange={(e) => setMinutes(Number(e.target.value))}>{HOURS.map(([m, t]) => <option key={m} value={m}>{t}</option>)}</select>
            </label>
          )}
        </div>
      )}
    </Block>
  );
}
