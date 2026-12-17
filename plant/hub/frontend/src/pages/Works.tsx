// 승인된 작업(IT-OPS, AI 17): 점검·훈련·배포를 미리 등록하고 다른 담당자가 승인한다.
// - 조사 결론이 "승인된 작업이었다"고 하면 허브가 이 목록의 시각·서버와 맞춰 본다. 기록 속의 승인 표시는 근거로 쓰지 않는다.
// - 등록한 사람은 승인할 수 없다(서버가 막는다). 승인한 뒤에는 고칠 수 없고, 바꾸려면 취소하고 새로 등록한다. 취소해도 지우지 않는다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import type { WorkList, WorkRow } from "../api";
import { dt } from "../lib/format";
import { formProblem, parseHosts, type WorkForm } from "../lib/works";
import { Badge, Block, Empty, ErrorLine, PageTitle, Refresh, errText, useLoad } from "../parts/Parts";

const EMPTY: WorkForm = { kind: "점검", title: "", starts: "", ends: "", hosts: "" };
const who = (id: string | null, name: string | null) => (id ? (name ? `${name}(${id})` : id) : "");

export default function Works() {
  const { data, error, loading, reload } = useLoad(() => get<WorkList>("op/works"), []);
  const rows = data?.works ?? [];
  return (
    <div>
      <PageTitle title="승인된 작업"><Refresh onClick={() => void reload()} /></PageTitle>
      <p className="m-0 mb-4 max-w-[900px]">
        점검·훈련·배포처럼 경보를 낼 수 있는 작업을 미리 등록하면, 다른 담당자가 승인한 작업만 조사에서 정상 작업의 근거로 인정합니다.
        로그나 프로그램 이름에 적힌 작업 번호는 꾸밀 수 있으므로 근거가 되지 않습니다.
      </p>
      <ErrorLine text={error} />
      <Block title="작업 목록">
        {rows.length === 0 ? <Empty>{loading ? "불러오는 중..." : "등록된 작업이 없습니다."}</Empty> : (
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead><tr><th>작업 번호</th><th>종류</th><th>제목</th><th>기간</th><th>서버</th><th>상태</th><th>등록</th><th>승인</th><th /></tr></thead>
              <tbody>{rows.map((w) => <Row key={w.work_seq} w={w} canEdit={!!data?.can_edit} reload={reload} />)}</tbody>
            </table>
          </div>
        )}
      </Block>
      {data && (data.can_edit ? <Register d={data} reload={reload} />
        : <Block title="작업 등록"><div className="text-ink-2">사번이 있는 IT 운영 담당자만 작업을 등록하고 승인할 수 있습니다.</div></Block>)}
    </div>
  );
}

function Row({ w, canEdit, reload }: { w: WorkRow; canEdit: boolean; reload: () => Promise<void> }) {
  const { notify, confirm } = useDialogs();
  const [busy, setBusy] = useState(false);
  async function act(kind: "approve" | "cancel") {
    const text = kind === "approve"
      ? `${w.work_no}을(를) 승인합니다.\n승인한 뒤에는 고칠 수 없고, 이 기간에 ${w.hosts.join(", ")}에서 난 경보는 이 작업으로 설명될 수 있습니다.`
      : `${w.work_no}을(를) 취소합니다.\n취소한 뒤에 난 경보는 이 작업으로 설명되지 않습니다.`;
    if (!(await confirm(text, { ok: kind === "approve" ? "승인" : "작업 취소", danger: kind === "cancel" }))) return;
    setBusy(true);
    try {
      await post(`op/works/${w.work_seq}/${kind}`, {});
      notify(kind === "approve" ? `${w.work_no}을(를) 승인했습니다.` : `${w.work_no}을(를) 취소했습니다.`);
    } catch (e) { notify(errText(e), "error"); } finally { setBusy(false); await reload(); }
  }
  return (
    <tr>
      <td className="whitespace-nowrap font-mono">{w.work_no}</td>
      <td className="whitespace-nowrap">{w.kind}</td>
      <td className="min-w-[160px]">{w.title}</td>
      <td className="t whitespace-nowrap">{dt(w.starts_at)}<br />{dt(w.ends_at)}</td>
      <td className="min-w-[80px]">{w.hosts.join(", ")}</td>
      <td className="whitespace-nowrap"><Badge name={w.state} />{w.canceled_at && <div className="text-[12px] text-ink-2">{dt(w.canceled_at)}</div>}</td>
      <td className="whitespace-nowrap">{who(w.registered_by, w.registered_name)}<div className="text-[12px] text-ink-2">{dt(w.registered_at)}</div></td>
      <td className="whitespace-nowrap">{w.approved_at ? <>{who(w.approved_by, w.approved_name)}<div className="text-[12px] text-ink-2">{dt(w.approved_at)}</div></> : ""}</td>
      <td className="w-[150px]">
        {canEdit && w.can_approve && <button className="btn btn-sm btn-primary mr-1" disabled={busy} onClick={() => void act("approve")}>승인</button>}
        {canEdit && w.mine && w.state === "승인대기" && <div className="text-[12px] text-ink-2">다른 담당자의 승인이 필요합니다.</div>}
        {canEdit && w.can_cancel && <button className="btn btn-sm btn-danger" disabled={busy} onClick={() => void act("cancel")}>취소</button>}
      </td>
    </tr>
  );
}

function Register({ d, reload }: { d: WorkList; reload: () => Promise<void> }) {
  const { notify } = useDialogs();
  const [f, setF] = useState<WorkForm>({ ...EMPTY, kind: d.kinds[0] ?? "점검" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const set = (k: keyof WorkForm) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  async function submit() {
    const problem = formProblem(f, d.max_days, d.max_hosts);
    if (problem) { setErr(problem); return; }
    setBusy(true); setErr("");
    try {
      const w = await post<WorkRow>("op/works", { kind: f.kind, title: f.title.trim(), starts_at: f.starts, ends_at: f.ends, hosts: parseHosts(f.hosts) });
      notify(`${w?.work_no ?? "작업"}을(를) 등록했습니다. 다른 담당자가 승인해야 조사에서 인정합니다.`);
      setF({ ...EMPTY, kind: f.kind });
      await reload();
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }
  return (
    <Block title="작업 등록">
      <div className="flex max-w-[760px] flex-col gap-3">
        <div className="grid grid-cols-[140px_minmax(0,1fr)] gap-3">
          <label className="fld"><span>종류</span>
            <select className="inp" value={f.kind} onChange={set("kind")}>{d.kinds.map((k) => <option key={k} value={k}>{k}</option>)}</select>
          </label>
          <label className="fld"><span>제목</span><input className="inp" maxLength={200} value={f.title} onChange={set("title")} /></label>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <label className="fld"><span>시작(한국 시각)</span><input className="inp" type="datetime-local" value={f.starts} onChange={set("starts")} /></label>
          <label className="fld"><span>끝(한국 시각)</span><input className="inp" type="datetime-local" value={f.ends} onChange={set("ends")} /></label>
        </div>
        <label className="fld"><span>서버</span>
          <input className="inp" value={f.hosts} onChange={set("hosts")} placeholder="app, db" />
        </label>
        <div className="text-[12px] text-ink-2">
          기간은 {d.max_days}일까지이고, 서버는 쉼표로 나누어 {d.max_hosts}개까지 적습니다. 전체를 뜻하는 이름은 받지 않으므로 작업이 닿는 서버만 적어 주십시오.
        </div>
        <ErrorLine text={err} />
        <div><button className="btn btn-primary" disabled={busy} onClick={() => void submit()}>등록</button></div>
      </div>
    </Block>
  );
}
