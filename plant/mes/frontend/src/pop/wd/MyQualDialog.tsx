// P04-08 내 자격 창 (04 5.8절). POP 용접 패널(P04-01)의 [내 자격] 버튼이 연다. 읽기만 한다.
//  위: 성명·사번·스탬프·소속(외부직원이면 소속업체)·용접사 상태
//  프로세스별: 자격 상태(유효 초록·만료임박 주황·만료·취소·자격없음 빨강), 마지막 사용일, 만료일, 남은 일수, 재시험 예정일
//  자격 범위: 유효 WPQ마다 번호·시험일·두께·외경·자세·F번호·백킹
//  최근 사용: 연속성 기록 최근 10줄
// 반장은 자기 작업반 명단의 용접사를 고를 수 있다(서버가 막는다). 판정은 서버가 한다 — 이 화면은 값을 보일 뿐이다.
import { useCallback, useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { errMsg, getCard, getPickList, type PickWelder, type QualState, type WelderCard } from "./welderApi";

const COLOR: Record<QualState, string> = {
  유효: "text-green-700", 만료임박: "text-orange-600", 만료: "text-red-700", 취소: "text-red-700", 자격없음: "text-red-700",
};
const th = "px-3 py-2 text-left text-base font-semibold text-slate-600";
const td = "px-3 py-2 text-lg";

export function MyQualDialog({ onClose }: PopDialogProps) {
  const { worker } = usePop();
  const [target, setTarget] = useState<number>(worker.worker_seq);
  const [card, setCard] = useState<WelderCard | null>(null);
  const [pick, setPick] = useState<PickWelder[]>([]);
  const [err, setErr] = useState("");

  const load = useCallback(async (seq: number) => {
    setErr("");
    try { setCard(await getCard(seq)); } catch (e) { setCard(null); setErr(errMsg(e)); }
  }, []);

  useEffect(() => { void load(target); }, [load, target]);
  useEffect(() => { getPickList().then((r) => setPick(r.can_pick ? r.rows : [])).catch(() => setPick([])); }, []);

  return (
    <Modal title="내 자격" onClose={onClose} wide>
      {pick.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-2">
          <BigButton tone={target === worker.worker_seq ? "primary" : "neutral"} onClick={() => setTarget(worker.worker_seq)}>내 자격</BigButton>
          {pick.filter((p) => p.worker_seq !== worker.worker_seq).map((p) => (
            <BigButton key={p.worker_seq} tone={target === p.worker_seq ? "primary" : "neutral"} onClick={() => setTarget(p.worker_seq)}>{p.stamp_no} {p.worker_name}</BigButton>
          ))}
        </div>
      )}
      {err && <div role="alert" className="mb-3 rounded bg-red-50 px-4 py-3 text-red-800">{err}</div>}
      {card && (
        <>
          <div className="mb-4 flex flex-wrap gap-x-8 gap-y-1 rounded bg-slate-100 px-4 py-3">
            <span className="font-bold">{card.worker.worker_name}</span>
            <span>사번 {card.worker.emp_no}</span>
            <span>스탬프 <b>{card.worker.stamp_no}</b></span>
            <span>{card.worker.is_external ? "소속업체" : "소속"} {card.worker.affiliation ?? "-"}</span>
            <span className={card.worker.status === "정지" ? "font-bold text-red-700" : ""}>용접사 {card.worker.status}</span>
          </div>

          <div className="mb-1 text-base font-semibold text-slate-600">프로세스별 자격</div>
          <table className="mb-4 w-full">
            <thead className="bg-slate-100"><tr><th className={th}>프로세스</th><th className={th}>상태</th><th className={th}>마지막 사용일</th><th className={th}>만료일</th><th className={th}>남은 일수</th><th className={th}>재시험 예정일</th></tr></thead>
            <tbody>
              {card.processes.map((p) => (
                <tr key={p.process} className="border-t border-slate-200">
                  <td className={td}>{p.process}</td>
                  <td className={`${td} font-bold ${COLOR[p.state]}`}>{p.state}</td>
                  <td className={td}>{p.last_used_date ?? "-"}</td><td className={td}>{p.expire_date ?? "-"}</td>
                  <td className={td}>{p.days_left === null ? "-" : p.days_left < 0 ? "지남" : `${p.days_left}일`}</td>
                  <td className={td}>{p.retest_plan_date ?? "-"}</td>
                </tr>
              ))}
              {card.processes.length === 0 && <tr><td colSpan={6} className="px-3 py-4 text-center text-slate-400">등록된 자격이 없습니다.</td></tr>}
            </tbody>
          </table>

          <div className="mb-1 text-base font-semibold text-slate-600">자격 범위 (유효 WPQ)</div>
          <table className="mb-4 w-full">
            <thead className="bg-slate-100"><tr><th className={th}>WPQ</th><th className={th}>시험일</th><th className={th}>두께 상한</th><th className={th}>외경 하한</th><th className={th}>자세</th><th className={th}>F번호</th><th className={th}>백킹</th></tr></thead>
            <tbody>
              {card.ranges.map((r) => (
                <tr key={r.wpq_no} className="border-t border-slate-200">
                  <td className={td}>{r.wpq_no}</td><td className={td}>{r.test_date}</td>
                  <td className={td}>{r.thk_max_mm ? `${r.thk_max_mm}mm` : "제한 없음"}</td><td className={td}>{r.od_min_mm ? `Ø${r.od_min_mm}` : "제한 없음"}</td>
                  <td className={td}>{r.positions || "-"}</td><td className={td}>{r.f_nos || "-"}</td><td className={td}>{r.backing ?? "-"}</td>
                </tr>
              ))}
              {card.ranges.length === 0 && <tr><td colSpan={7} className="px-3 py-4 text-center text-slate-400">유효한 WPQ가 없습니다.</td></tr>}
            </tbody>
          </table>

          <div className="mb-1 text-base font-semibold text-slate-600">최근 사용 (10줄)</div>
          <table className="w-full">
            <thead className="bg-slate-100"><tr><th className={th}>일자</th><th className={th}>프로세스</th><th className={th}>출처</th><th className={th}>이음번호</th><th className={th}>작업지시</th></tr></thead>
            <tbody>
              {card.recent.map((r, i) => (
                <tr key={`${r.used_date}-${r.process}-${i}`} className="border-t border-slate-200">
                  <td className={td}>{r.used_date}</td><td className={td}>{r.process}</td><td className={td}>{r.src_kind}</td>
                  <td className={td}>{r.joint_nos.join(" ~ ") || "-"}</td><td className={td}>{r.wo_nos.join(", ") || "-"}</td>
                </tr>
              ))}
              {card.recent.length === 0 && <tr><td colSpan={5} className="px-3 py-4 text-center text-slate-400">기록이 없습니다.</td></tr>}
            </tbody>
          </table>
        </>
      )}
    </Modal>
  );
}
