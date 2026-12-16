// AI에게 조사 맡겨 보기(AI 02 9.9절): 실습망에서 벌였던 일의 기록을 지금 시각으로 다시 넣고 AI가 그 자리에서 조사하게 한다. 시연 서버에서만 보인다.
import { post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { useNavigate } from "react-router";
import type { DrillBoard } from "../api";
import { Block, errText } from "./Parts";

const GROUPS = [["운영", "평소 운영에서 생기는 문제"], ["보안", "보안 사고"]] as const;

export function Drill({ b, reload }: { b: DrillBoard & { on: true }; reload: () => Promise<void> }) {
  const navigate = useNavigate();
  const { notify } = useDialogs();
  const [busy, setBusy] = useState("");
  async function start(c: string) {
    setBusy(c);
    try {
      navigate(`/investigations/${(await post<{ inv_seq: number }>("op/drills", { case: c })).inv_seq}`);
    } catch (e) { notify(errText(e), "error"); setBusy(""); await reload(); }
  }
  const stop = b.running != null || b.left === 0;
  return (
    <Block title="AI에게 조사 맡겨 보기" className="mb-8">
      <p className="m-0 mb-4 max-w-[900px] text-ink-2">
        문제를 하나 고르면 실습용 서버에서 실제로 남은 기록과 경보를 지금 시각으로 다시 넣습니다. 이 서버를 멈추거나 공격하지는 않습니다.{" "}
        {b.model ? `AI(${b.model})가 기록을 골라 보며 원인을 찾고, 1분쯤 걸립니다.` : "지금은 외부 AI 모델이 꺼져 있어 정해진 규칙으로 원인을 찾습니다."}
      </p>
      <div className="drills">{GROUPS.map(([g, name]) => (
        <section key={g}>
          <h3>{name}</h3>
          <ul className="acts">{b.cases.filter((c) => c.group === g).map((c) => (
            <li key={c.case}>
              <div><b>{c.title}</b><div className="text-[13px] text-ink-2">{c.story}</div></div>
              <button className="btn self-center" disabled={stop || busy !== ""} aria-label={`조사 시작: ${c.title}`} onClick={() => void start(c.case)}>{busy === c.case ? "시작하는 중" : "조사 시작"}</button>
            </li>
          ))}</ul>
        </section>
      ))}</div>
      <div className="mt-2 text-[12px] text-ink-2" role="status">
        {b.running != null ? <>AI가 다른 문제를 조사하고 있습니다. <button className="link" onClick={() => navigate(`/investigations/${b.running}`)}>조사 보기</button></>
          : b.left === 0 ? `24시간 동안 맡길 수 있는 ${b.per_day}번을 모두 썼습니다. 아래의 지난 조사 기록을 봐 주세요.` : `24시간에 ${b.per_day}번까지 맡길 수 있고, ${b.left}번 남았습니다.`}
      </div>
    </Block>
  );
}
