// AI에게 조사 맡겨 보기(AI 02 9.9절): `live`인 문제는 이 서버에서 실제로 일으키고(ERP 멈춤, DB 로그, 로그 볼륨), 나머지는 실습망에서 벌였던 일의 기록을 지금 시각으로 다시 넣는다. 시연 서버에서만 보인다.
import { post, useDialogs } from "@plant/ui";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import type { DrillBoard } from "../api";
import { liveText } from "../lib/live";
import { Block, errText } from "./Parts";

const GROUPS = [["운영", "평소 운영에서 생기는 문제"], ["보안", "보안 사고"]] as const;

export function Drill({ b, reload }: { b: DrillBoard & { on: true }; reload: () => Promise<void> }) {
  const navigate = useNavigate();
  const { notify } = useDialogs();
  const [busy, setBusy] = useState("");
  const [params, setParams] = useSearchParams();
  const came = useRef(false);
  async function start(c: string, replace = false) {
    setBusy(c);
    try {
      navigate(`/investigations/${(await post<{ inv_seq: number }>("op/drills", { case: c })).inv_seq}`, { replace });
    } catch (e) {
      const last = b.cases.find((x) => x.case === c)?.last, show = last ?? b.running;  // 새로 시작하지 못해도 볼 것을 보여 준다
      notify(last ? `${errText(e)} 같은 문제의 지난 조사 결과를 보여 드립니다.` : show ? "AI가 다른 문제를 조사하고 있어 그 과정을 보여 드립니다. 끝나면 새로 맡길 수 있습니다." : errText(e), show ? undefined : "error");
      if (show) { navigate(`/investigations/${show}`, { replace }); return; }
      setBusy("");
      await reload();
    }
  }
  const want = params.get("start");
  useEffect(() => {  // 서버 첫 화면에서 문제를 골라 들어왔다. 주소에서 지워 새로 고침으로 다시 시작되지 않게 한다
    if (!want || came.current) return;
    came.current = true;
    setParams({}, { replace: true });
    if (b.cases.some((c) => c.case === want)) void start(want, true);
  });
  const stop = b.running != null || b.left === 0;
  return (
    <Block title="AI에게 조사 맡겨 보기" className="mb-8">
      <p className="m-0 mb-4 max-w-[900px] text-ink-2">
        {b.cases.some((c) => c.live)
          ? <>문제를 하나 고르면 AI가 원인을 조사합니다. <b>실제 장애</b>로 표시한 문제는 이 서버에서 정말로 일으킵니다.{b.cases.every((c) => c.live) ? " 경보와 기록은 모두 운영 수집기가 보낸 것입니다." : " 나머지는 이 서버에 없는 장비의 문제라, 실습용 서버에서 실제로 남은 기록을 지금 시각으로 다시 넣습니다."}{" "}</>
          : <>문제를 하나 고르면 실습용 서버에서 실제로 남은 기록과 경보를 지금 시각으로 다시 넣습니다. 이 서버를 멈추거나 공격하지는 않습니다.{" "}</>}
        {b.model ? `AI(${b.model})가 기록을 골라 보며 원인을 찾고, 1분쯤 걸립니다.` : "지금은 외부 AI 모델이 꺼져 있어 정해진 규칙으로 원인을 찾습니다."}
      </p>
      <div className="drills">{GROUPS.map(([g, name]) => (
        <section key={g}>
          <h3>{name}</h3>
          <ul className="acts">{b.cases.filter((c) => c.group === g).map((c) => (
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
        {b.running != null ? <>AI가 다른 문제를 조사하고 있습니다. <button className="link" onClick={() => navigate(`/investigations/${b.running}`)}>조사 보기</button></>
          : b.left == null ? null : b.left === 0 ? `24시간 동안 맡길 수 있는 ${b.per_day}번을 모두 썼습니다. 아래의 지난 조사 기록을 봐 주세요.` : `24시간에 ${b.per_day}번까지 맡길 수 있고, ${b.left}번 남았습니다.`}
      </div>
    </Block>
  );
}
