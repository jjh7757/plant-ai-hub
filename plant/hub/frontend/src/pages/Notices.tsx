// 알림함(누구나): 나에게 온 알림과 내 그룹에 온 알림(`sy_notice`). 승인 대기·결과·실행 실패·넘긴 문의 등.
// 그룹 알림은 그룹의 누가 읽든 한 번 읽음으로 표시된다. 알림에는 직원 원문이 없고 번호만 있다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { Link } from "react-router";
import type { Notice } from "../api";
import { dt } from "../lib/format";
import { useMe } from "../shell/MeContext";
import { Card, Empty, ErrorLine, PageTitle, errText, useLoad } from "../parts/Parts";

export default function Notices() {
  const { notify } = useDialogs();
  const { me, reload: reloadMe } = useMe();
  const [unread, setUnread] = useState(false);
  const { data, error, reload } = useLoad(() => get<{ notices: Notice[]; unread: number }>(`sy/notices${unread ? "?unread=true" : ""}`), [unread]);
  const menuKeys = new Set(me?.menu.map((m) => m.key));

  async function read(n: Notice) {
    if (n.read_at) return;
    try { await post(`sy/notices/${n.notice_seq}/read`); await reload(); await reloadMe(); } catch (e) { notify(errText(e), "error"); }
  }
  const link = (n: Notice) => {
    const no = typeof n.body?.approval_no === "string" ? n.body.approval_no : null;
    if (no && menuKeys.has("approvals")) return <Link className="text-accent underline" to={`/approvals/${no}`} onClick={() => void read(n)}>{no} 열기</Link>;
    if (n.to_group === null && n.conversation_id && menuKeys.has("helpdesk")) return <Link className="text-accent underline" to={`/helpdesk/${n.conversation_id}`} onClick={() => void read(n)}>대화 {n.conversation_id}</Link>;
    if (typeof n.body?.inv_seq === "number" && menuKeys.has("investigations")) return <Link className="text-accent underline" to={`/investigations/${n.body.inv_seq}`} onClick={() => void read(n)}>조사 기록 {n.body.inv_seq}</Link>;
    return null;
  };
  const text = (n: Notice) => (typeof n.body?.text === "string" ? n.body.text : "");
  return (
    <div>
      <PageTitle title="알림함">
        <label className="flex items-center gap-1"><input type="checkbox" checked={unread} onChange={(e) => setUnread(e.target.checked)} />안 읽은 것만</label>
        <button className="btn" onClick={() => void reload()}>새로 고침</button>
      </PageTitle>
      <ErrorLine text={error} />
      <Card title={`알림 ${data?.notices.length ?? 0} · 안 읽음 ${data?.unread ?? 0}`}>
        {!data || data.notices.length === 0 ? <Empty>알림이 없습니다.</Empty> : (
          <table className="tbl">
            <thead><tr><th>받은 시각</th><th>종류</th><th>제목</th><th>받는 곳</th><th></th><th>읽음</th></tr></thead>
            <tbody>
              {data.notices.map((n) => (
                <tr key={n.notice_seq} className={n.read_at ? "" : "font-semibold"}>
                  <td className="whitespace-nowrap">{dt(n.created_at)}</td>
                  <td><span className="badge">{n.kind}</span></td>
                  <td>{n.title}{text(n) && <div className="font-normal text-ink-2">{text(n)}</div>}</td>
                  <td>{n.to_group ?? "나"}</td>
                  <td>{link(n)}</td>
                  <td className="whitespace-nowrap">{n.read_at ? <span className="font-normal text-ink-2">{dt(n.read_at)}</span>
                    : <button className="btn" onClick={() => void read(n)}>읽음</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
