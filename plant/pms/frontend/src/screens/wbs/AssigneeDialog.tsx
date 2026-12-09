// 담당자(자원 배정) 창: 팀 멤버 체크 + 단위(%) + 대표. 저장하면 표의 칸이 고쳐지고, 서버 저장은 [저장] 때 함께 된다 (02 5.3절).
import { Modal } from "@plant/ui";
import { useState } from "react";
import { toAssignees, type Assignee, type TeamMember } from "../../logic/assignees";

export function AssigneeDialog({ team, current, onSave, onClose }: {
  team: TeamMember[]; current: Assignee[]; onSave: (list: Assignee[]) => void; onClose: () => void;
}) {
  const cand = team.filter((m) => m.can_assign !== false);
  const [sel, setSel] = useState<Record<number, { pct: number; main: boolean }>>(() =>
    Object.fromEntries(current.map((a) => [a.user_seq, { pct: a.unit_pct ?? 100, main: !!a.is_main }])));

  const toggle = (u: number, on: boolean) => setSel((s) => {
    const n = { ...s };
    if (on) n[u] = { pct: 100, main: false }; else delete n[u];
    return n;
  });
  const setMain = (u: number) => setSel((s) => Object.fromEntries(Object.entries(s).map(([k, v]) => [k, { ...v, main: Number(k) === u }])));

  function save() {
    const picked = cand.filter((m) => sel[m.user_seq]).map((m) => ({ user_seq: m.user_seq, user_name: m.user_name, unit_pct: sel[m.user_seq]!.pct, is_main: sel[m.user_seq]!.main }));
    // 팀 후보가 아닌데 이미 배정된 사람은 그대로 둔다(서버가 후보 검사를 한다)
    const keep = current.filter((a) => !cand.some((m) => m.user_seq === a.user_seq)).map((a) => ({ user_seq: a.user_seq, user_name: a.user_name ?? String(a.user_seq), unit_pct: a.unit_pct ?? 100, is_main: !!a.is_main }));
    onSave(toAssignees([...picked, ...keep]));
  }

  return (
    <Modal title="자원 배정" onClose={onClose} width={520}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" onClick={save}>저장</button></>}>
      <table className="w-full border-collapse" aria-label="팀 멤버">
        <thead><tr className="bg-head text-left">
          <th className="border border-line-soft px-1.5 py-0.5 w-8">선택</th><th className="border border-line-soft px-1.5 py-0.5">이름</th>
          <th className="border border-line-soft px-1.5 py-0.5">부서</th><th className="border border-line-soft px-1.5 py-0.5 w-20">단위(%)</th><th className="border border-line-soft px-1.5 py-0.5 w-12">대표</th>
        </tr></thead>
        <tbody>
          {cand.map((m) => {
            const s = sel[m.user_seq];
            return (
              <tr key={m.user_seq}>
                <td className="border border-line-soft px-1.5 py-0.5 text-center"><input type="checkbox" aria-label={`${m.user_name} 선택`} checked={!!s} onChange={(e) => toggle(m.user_seq, e.target.checked)} /></td>
                <td className="border border-line-soft px-1.5 py-0.5">{m.user_name}</td>
                <td className="border border-line-soft px-1.5 py-0.5 text-ink-2">{m.dept_name ?? ""}</td>
                <td className="border border-line-soft px-1 py-0.5">
                  <input className="inp num" type="number" min={1} max={100} disabled={!s} value={s?.pct ?? ""} aria-label={`${m.user_name} 단위`}
                    onChange={(e) => setSel((x) => ({ ...x, [m.user_seq]: { ...x[m.user_seq]!, pct: Number(e.target.value) } }))} />
                </td>
                <td className="border border-line-soft px-1.5 py-0.5 text-center"><input type="radio" name="main" disabled={!s} checked={!!s?.main} aria-label={`${m.user_name} 대표`} onChange={() => setMain(m.user_seq)} /></td>
              </tr>
            );
          })}
          {cand.length === 0 && <tr><td colSpan={5} className="p-3 text-ink-2">배정할 수 있는 팀 멤버가 없습니다.</td></tr>}
        </tbody>
      </table>
    </Modal>
  );
}
