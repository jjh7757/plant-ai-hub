// 알림함(누구나): 나에게 온 알림과 내 그룹에 온 알림(`sy_notice`). 승인 대기·결과·실행 실패·넘긴 문의 등.
// 그룹 알림은 그룹의 누가 읽든 한 번 읽음으로 표시된다. 알림에는 직원 원문이 없고 번호만 있다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { Link } from "react-router";
import type { Notice } from "../api";
import { dt } from "../lib/format";
import { useMe } from "../shell/MeContext";
import { Empty, ErrorLine, PageTitle, Refresh, Tabs, errText, useLoad } from "../parts/Parts";

const KIND: Record<string, string> = { 승인대기: "승인 요청", 승인결과: "승인 결과", 실행실패: "실행 실패", 경보조사: "조사 결과", 긴급경보: "긴급 경보", 티켓: "헬프데스크" };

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
  /** 그 알림이 가리키는 화면. 메뉴에 없는 화면이면 잇지 않는다. */
  const target = (n: Notice): string | null => {
    const no = typeof n.body?.approval_no === "string" ? n.body.approval_no : null;
    if (no && menuKeys.has("approvals")) return `/approvals/${no}`;
    if (n.to_group === null && n.conversation_id && menuKeys.has("helpdesk")) return `/helpdesk/${n.conversation_id}`;
    if (typeof n.body?.inv_seq === "number" && menuKeys.has("investigations")) return `/investigations/${n.body.inv_seq}`;
    return null;
  };
  const text = (n: Notice) => (typeof n.body?.text === "string" ? n.body.text : "");
  return (
    <div>
      <PageTitle title="알림">
        <Refresh onClick={() => void reload()} />
      </PageTitle>
      <Tabs items={[{ key: "all", label: "전체" }, { key: "unread", label: `새 알림 ${data?.unread ?? 0}` }]} on={unread ? "unread" : "all"} onPick={(k) => setUnread(k === "unread")} />
      <ErrorLine text={error} />
      {!data || data.notices.length === 0 ? <Empty>{data ? "알림이 없습니다." : "불러오는 중..."}</Empty> : (
        <table className="tbl">
          <thead><tr><th>알림</th><th>종류</th><th>시각</th><th></th></tr></thead>
          <tbody>
            {data.notices.map((n) => (
              <tr key={n.notice_seq}>
                <td>
                  {target(n) ? <Link className="link" to={target(n)!} onClick={() => void read(n)}>{n.title}</Link> : <span className={n.read_at ? "text-ink-2" : ""}>{n.title}</span>}
                  {text(n) && <div className="text-ink-2">{text(n)}</div>}
                </td>
                <td className="whitespace-nowrap text-ink-2">{KIND[n.kind] ?? n.kind}</td><td className="t">{dt(n.created_at)}</td>
                <td className="n">{!n.read_at && <button className="btn btn-sm" onClick={() => void read(n)}>확인</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
