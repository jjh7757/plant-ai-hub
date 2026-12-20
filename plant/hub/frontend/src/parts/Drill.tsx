// AI에게 조사 맡겨 보기(AI 02 9.9절): `live`인 문제는 이 서버에서 실제로 일으키고(ERP 멈춤, DB 로그, 로그 볼륨), 나머지는 실습망에서 벌였던 일의 기록을 지금 시각으로 다시 넣는다. 시연 서버에서만 보인다.
// 9.9.1절: 실제 장애는 모니터링 화면(`where="monitor"`)에서 일으키고 그 화면에 머문다. 경보 조사 목록(`where="list"`)에는 저장된 기록 문제만 남는다.
import { post, useDialogs } from "@plant/ui";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import type { DrillBoard } from "../api";
import { monitorTarget } from "../lib/drillFlow";
import { liveText } from "../lib/live";
import { Block, errText } from "./Parts";

const GROUPS = [["운영", "평소 운영에서 생기는 문제"], ["보안", "보안 사고"]] as const;

export function Drill({ b, reload, where, onStarted }: { b: DrillBoard & { on: true }; reload: () => Promise<void>; where: "monitor" | "list"; onStarted?: (seq: number, group: string) => void }) {
  const navigate = useNavigate();
  const { notify } = useDialogs();
  const [busy, setBusy] = useState("");
  const [params, setParams] = useSearchParams();
  const came = useRef(false);
  const inMonitor = where === "monitor";
  const shown = b.cases.filter((c) => inMonitor || !c.live);
  async function start(c: string, replace = false) {
    setBusy(c);
    const found = b.cases.find((x) => x.case === c), live = !!found?.live;
    try {
      const seq = (await post<{ inv_seq: number }>("op/drills", { case: c })).inv_seq;
      if (inMonitor && live) { onStarted?.(seq, found?.group ?? ""); setBusy(""); await reload(); return; }  // 모니터링 화면에 머문다
      navigate(`/investigations/${seq}`, { replace });
    } catch (e) {
      if (inMonitor && live) { notify(errText(e), "error"); setBusy(""); await reload(); return; }
      const last = b.cases.find((x) => x.case === c)?.last, show = last ?? b.running;  // 새로 시작하지 못해도 볼 것을 보여 준다
      notify(last ? `${errText(e)} 같은 문제의 지난 조사 결과를 보여 드립니다.` : show ? "다른 문제를 조사하고 있어 그 과정을 보여 드립니다. 끝나면 새로 맡길 수 있습니다." : errText(e), show ? undefined : "error");
      if (show) { navigate(`/investigations/${show}`, { replace }); return; }
      setBusy("");
      await reload();
    }
  }
  const want = params.get("start");
  useEffect(() => {  // 서버 첫 화면에서 문제를 골라 들어왔다. 주소에서 지워 새로 고침으로 다시 시작되지 않게 한다
    if (!want || came.current) return;
    came.current = true;
    if (!inMonitor) {  // 옛 주소: 실제 장애는 모니터링 화면에서 시작한다
      const to = monitorTarget(want, b.cases);
      if (to) { navigate(to, { replace: true }); return; }
    }
    setParams({}, { replace: true });
    if (b.cases.some((c) => c.case === want)) void start(want, true);
  });
  const stop = b.running != null || b.left === 0;
  const anyLive = b.cases.some((c) => c.live);
  return (
    <>
      {!inMonitor && anyLive && <p className="mb-4 text-ink-2">사고는 <Link className="link" to="/monitor">모니터링 화면</Link>에서 일으킵니다.</p>}
      {shown.length > 0 && (
        <Block title={inMonitor ? "조사 체험" : "조사 맡겨 보기"} className="mb-8">
          <p className="m-0 mb-4 max-w-[900px] text-ink-2">
            {inMonitor
              ? <>단추를 누르면 그 문제가 이 서버에서 실제로 생깁니다. 운영 수집기가 이상을 잡으면 이 화면에서 문제가 난 곳이 빨개지고, 경보 조사 에이전트가 원인을 조사합니다.{b.cases.every((c) => c.live) ? "" : " 이 서버에 없는 장비의 문제는 실습용 서버에서 실제로 남은 기록을 지금 시각으로 다시 넣고 조사 화면으로 갑니다."}{" "}</>
              : <>문제를 하나 고르면 실습용 서버에서 실제로 남은 기록과 경보를 지금 시각으로 다시 넣습니다. 이 서버를 멈추거나 공격하지는 않습니다.{" "}</>}
            {b.model ? `AI(${b.model})가 기록을 골라 보며 원인을 찾고, ${inMonitor ? "경보가 뜨고 조사가 끝나기까지 1~2분쯤" : "1분쯤"} 걸립니다.` : "지금은 외부 AI 모델이 꺼져 있어 정해진 규칙으로 원인을 찾습니다."}
          </p>
          <div className="drills">{GROUPS.map(([g, name]) => (
            <section key={g}>
              <h3>{name}</h3>
              <ul className="acts">{shown.filter((c) => c.group === g).map((c) => (
                <li key={c.case}>
                  <div><b>{c.title}</b>{c.live && <span className="badge badge-bad ml-2">실제 장애</span>}
                    <div className="text-[13px] text-ink-2">{c.story}{c.live && ` ${liveText(c.case)?.harm ?? ""}`}</div></div>
                  {stop && c.last ? <button className="btn self-center" aria-label={`지난 결과 보기: ${c.title}`} onClick={() => navigate(`/investigations/${c.last}`)}>지난 결과 보기</button>
                    : <button className="btn self-center" disabled={stop || busy !== ""} aria-label={`${c.live ? liveText(c.case)?.button ?? "조사 시작" : "조사 시작"}: ${c.title}`} onClick={() => void start(c.case)}>{busy === c.case ? "시작하는 중" : c.live ? liveText(c.case)?.button ?? "조사 시작" : "조사 시작"}</button>}
                </li>
              ))}</ul>
            </section>
          ))}</div>
          <div className="mt-2 text-[12px] text-ink-2" role="status">
            {b.running != null ? <>다른 문제를 조사하고 있습니다. <button className="link" onClick={() => navigate(`/investigations/${b.running}`)}>조사 보기</button></>
              : b.left == null ? null : b.left === 0 ? `24시간 동안 맡길 수 있는 ${b.per_day}번을 모두 썼습니다. 지난 조사 기록은 경보 조사 화면에서 볼 수 있습니다.` : `24시간에 ${b.per_day}번까지 맡길 수 있고, ${b.left}번 남았습니다.`}
          </div>
        </Block>
      )}
    </>
  );
}
