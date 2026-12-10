// 01-06 내 정보 (01 5.6절): 탭 여섯 [기본] [비밀번호 변경] [2단계 인증] [알림 수신 설정] [바로가기] [내 로그인 기록].
// 인사 정보는 ERP에서 고치므로 [기본]·[2단계 인증]은 읽기만이다. 부재 표시와 부재설정(02-06)으로 가는 링크는 [기본] 위에 둔다.
import { ApiError, api, get, post, setCsrfToken, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { FormRow } from "../parts/FormRow";
import { TabStrip } from "../parts/TabStrip";
import { Badge } from "../parts/Badge";
import { DataTable } from "../parts/DataTable";
import { errMsg, fmtDateTime } from "../lib/format";

type Tab = "basic" | "password" | "mfa" | "prefs" | "shortcuts" | "logins";
const TABS: { id: Tab; label: string }[] = [
  { id: "basic", label: "기본" }, { id: "password", label: "비밀번호 변경" }, { id: "mfa", label: "2단계 인증" },
  { id: "prefs", label: "알림 수신 설정" }, { id: "shortcuts", label: "바로가기" }, { id: "logins", label: "내 로그인 기록" },
];

interface Me {
  user: {
    user_id: string; emp_no: string; name: string; name_en: string | null; dept_cd: string | null; dept_name: string | null;
    work_dept_cd: string | null; work_dept_name: string | null; grade: string | null; duty: string | null; email: string | null; office_tel: string | null;
  };
  label: string;
  absence: { text: string; absence_seq: number; from_date: string; to_date: string; delegate_emp_no: string | null } | null;
  mfa: { required: boolean; method: string | null; sent_to: string | null };
}

export default function MyInfo() {
  const [tab, setTab] = useState<Tab>("basic");
  const [me, setMe] = useState<Me | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { get<Me>("me").then(setMe).catch((e) => setErr(errMsg(e, "내 정보를 받지 못했습니다."))); }, []);

  return (
    <div className="mx-auto max-w-[860px] p-3" data-screen="01-06">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h1 className="mr-2 text-[15px] font-semibold">내 정보</h1>
        {me && <span className="text-ink-2">{me.label}</span>}
        {me?.absence && <Badge tone="warn">{me.absence.text}</Badge>}
        <span className="flex-1" />
        <Link to="/approval/settings/absence" className="btn inline-flex items-center">부재설정</Link>
      </div>
      <TabStrip tabs={TABS} value={tab} onChange={setTab} />
      <div className="panel border-t-0 p-3">
        {err && <div className="text-danger" role="alert">{err}</div>}
        {tab === "basic" && (me ? <Basic me={me} /> : !err && <Loading />)}
        {tab === "password" && <PasswordTab />}
        {tab === "mfa" && (me ? <Mfa me={me} /> : !err && <Loading />)}
        {tab === "prefs" && <PrefsTab />}
        {tab === "shortcuts" && <ShortcutsTab />}
        {tab === "logins" && <LoginsTab />}
      </div>
    </div>
  );
}

const Loading = () => <div className="text-ink-2">불러오는 중...</div>;
const Ro = ({ value }: { value: string | null | undefined }) => <input className="inp" readOnly value={value ?? ""} />;

function Basic({ me }: { me: Me }) {
  const u = me.user;
  return (
    <div>
      <p className="mb-3 text-ink-2">인사 정보는 ERP에서 고칩니다.</p>
      <FormRow label="사번"><Ro value={u.emp_no} /></FormRow>
      <FormRow label="이름"><Ro value={u.name} /></FormRow>
      <FormRow label="영문성명"><Ro value={u.name_en} /></FormRow>
      <FormRow label="부서"><Ro value={u.dept_name} /></FormRow>
      <FormRow label="근무부서"><Ro value={u.work_dept_name} /></FormRow>
      <FormRow label="직급"><Ro value={u.grade} /></FormRow>
      <FormRow label="직책"><Ro value={u.duty} /></FormRow>
      <FormRow label="이메일"><Ro value={u.email} /></FormRow>
      <FormRow label="사내전화"><Ro value={u.office_tel} /></FormRow>
    </div>
  );
}

function Mfa({ me }: { me: Me }) {
  return (
    <div>
      <FormRow label="대상 여부"><Ro value={me.mfa.required ? "대상" : "대상 아님"} /></FormRow>
      <FormRow label="수단"><Ro value={me.mfa.method} /></FormRow>
      <FormRow label="받는 주소"><Ro value={me.mfa.sent_to} /></FormRow>
    </div>
  );
}

function PasswordTab() {
  const { notify } = useDialogs();
  const [rules, setRules] = useState("");
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [errs, setErrs] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { get<{ text: string }>("auth/password-rules").then((r) => setRules(r.text)).catch(() => {}); }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next !== again) { setErrs(["새 비밀번호와 확인이 다릅니다."]); return; }
    setBusy(true); setErrs([]);
    try {
      // 비밀번호를 바꾸면 세션이 새로 열리고 CSRF 토큰도 바뀐다. 받은 값으로 갈아야 뒤의 요청이 403이 아니다.
      const r = await post<{ csrf_token?: string }>("auth/password", { current_password: cur, new_password: next });
      if (r?.csrf_token) setCsrfToken(r.csrf_token);
      setCur(""); setNext(""); setAgain("");
      notify("비밀번호를 바꿨습니다.");
    } catch (x) {
      const list = x instanceof ApiError && x.errors.length ? x.errors.map((f) => f.message) : [errMsg(x)];
      setErrs([...new Set(list)]);
    } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="max-w-[560px]">
      {rules && <div className="mb-3 whitespace-pre-line border border-line-soft bg-ro p-2 text-[12px] text-ink-2">{rules}</div>}
      <FormRow label="현재 비밀번호" required><input className="inp" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></FormRow>
      <FormRow label="새 비밀번호" required><input className="inp" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></FormRow>
      <FormRow label="새 비밀번호 확인" required><input className="inp" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></FormRow>
      {errs.length > 0 && <ul className="mb-2 text-danger" role="alert">{errs.map((m) => <li key={m}>{m}</li>)}</ul>}
      <div className="flex justify-end"><button className="btn btn-primary" disabled={busy || !cur || !next || !again}>변경</button></div>
    </form>
  );
}

interface PrefRule {
  rule_seq: number; rule_cd: string; rule_name: string; owner_doc: string | null; importance: string | null; timing: string | null;
  screen_available: boolean; mail_available: boolean; mandatory: boolean; locked: boolean; locked_reason: string | null; screen: boolean; mail: boolean;
}

function PrefsTab() {
  const { notify } = useDialogs();
  const [rules, setRules] = useState<PrefRule[] | null>(null);
  const [edit, setEdit] = useState<Record<string, { screen: boolean; mail: boolean }>>({});
  const [err, setErr] = useState("");
  const load = useCallback(() => {
    get<{ rules: PrefRule[] }>("me/prefs").then((r) => { setRules(r.rules); setEdit({}); setErr(""); }).catch((e) => setErr(errMsg(e)));
  }, []);
  useEffect(() => { load(); }, [load]);

  const val = (r: PrefRule, ch: "screen" | "mail") => edit[r.rule_cd]?.[ch] ?? r[ch];
  const set = (r: PrefRule, ch: "screen" | "mail", v: boolean) =>
    setEdit((m) => ({ ...m, [r.rule_cd]: { screen: val(r, "screen"), mail: val(r, "mail"), [ch]: v } }));
  const changed = useMemo(() => (rules ?? []).filter((r) => edit[r.rule_cd] && (edit[r.rule_cd].screen !== r.screen || edit[r.rule_cd].mail !== r.mail)), [rules, edit]);

  async function save() {
    try {
      const items = changed.map((r) => ({ rule_cd: r.rule_cd, screen: edit[r.rule_cd].screen, mail: edit[r.rule_cd].mail }));
      const r = await api<{ updated: number; rules: PrefRule[] }>("PUT", "me/prefs", { items });
      setRules(r.rules); setEdit({}); setErr("");
      notify(`저장했습니다. (바뀐 규칙 ${r.updated}건)`);
    } catch (e) { setErr(errMsg(e)); }
  }

  if (!rules) return err ? <div className="text-danger" role="alert">{err}</div> : <Loading />;
  return (
    <div>
      <p className="mb-2 text-ink-2">알림마다 화면·메일로 받을지 정합니다. 회색은 끌 수 없는 알림입니다.</p>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      <DataTable<PrefRule> rows={rules} rowKey={(r) => r.rule_cd} empty="받을 수 있는 알림이 없습니다."
        rowClass={(r) => (r.locked ? "bg-ro text-ink-2" : "")}
        columns={[
          { key: "n", header: "알림", render: (r) => <span>{r.rule_name}{r.locked && <span className="ml-2 text-[11px]" title={r.locked_reason ?? ""}>{r.locked_reason ?? "끌 수 없음"}</span>}</span> },
          { key: "i", header: "중요도", render: (r) => r.importance ?? "" },
          { key: "s", header: "화면", className: "text-center", render: (r) => (
            <input type="checkbox" aria-label={`${r.rule_name} 화면`} checked={val(r, "screen")} disabled={r.locked || !r.screen_available} onChange={(e) => set(r, "screen", e.target.checked)} />) },
          { key: "m", header: "메일", className: "text-center", render: (r) => (
            <input type="checkbox" aria-label={`${r.rule_name} 메일`} checked={val(r, "mail")} disabled={r.locked || !r.mail_available} onChange={(e) => set(r, "mail", e.target.checked)} />) },
        ]} />
      <div className="mt-2 flex justify-end gap-1.5">
        <button className="btn" disabled={!changed.length} onClick={load}>되돌리기</button>
        <button className="btn btn-primary" disabled={!changed.length} onClick={() => void save()}>저장</button>
      </div>
    </div>
  );
}

interface SC { shortcut_seq: number; label: string; url: string; new_tab: boolean; sort_order: number }
interface SCList { system: SC[]; selected: SC[]; available: SC[] }

function ShortcutsTab() {
  const { notify } = useDialogs();
  const [data, setData] = useState<SCList | null>(null);
  const [order, setOrder] = useState<number[]>([]);
  const [err, setErr] = useState("");
  const apply = (r: SCList) => { setData(r); setOrder(r.selected.map((s) => s.shortcut_seq)); setErr(""); };
  useEffect(() => { get<SCList>("me/shortcuts").then(apply).catch((e) => setErr(errMsg(e))); }, []);
  if (!data) return err ? <div className="text-danger" role="alert">{err}</div> : <Loading />;

  const all = new Map([...data.selected, ...data.available].map((s) => [s.shortcut_seq, s]));
  const unattached = data.available.filter((s) => !order.includes(s.shortcut_seq));
  const move = (i: number, d: number) => setOrder((o) => { const n = [...o]; const j = i + d; if (j < 0 || j >= n.length) return n; [n[i], n[j]] = [n[j], n[i]]; return n; });
  const dirty = order.join() !== data.selected.map((s) => s.shortcut_seq).join();
  async function save() {
    try { apply(await api<SCList>("PUT", "me/shortcuts", { shortcut_seqs: order })); notify("저장했습니다."); } catch (e) { setErr(errMsg(e)); }
  }
  return (
    <div className="space-y-4">
      {err && <div className="text-danger" role="alert">{err}</div>}
      <div>
        <div className="mb-1 font-semibold">시스템 링크 <span className="font-normal text-ink-2">(모두에게 보이고 바꿀 수 없습니다)</span></div>
        <div className="flex flex-wrap gap-1">{data.system.map((s) => <Badge key={s.shortcut_seq}>{s.label}</Badge>)}</div>
      </div>
      <div>
        <div className="mb-1 font-semibold">붙인 선택 링크 (보이는 순서)</div>
        {order.length === 0 && <div className="text-ink-2">붙인 것이 없습니다.</div>}
        {order.map((seq, i) => (
          <div key={seq} className="flex items-center gap-1 border-b border-line-soft py-1">
            <span className="flex-1">{all.get(seq)?.label}</span>
            <button className="btn" aria-label="위로" disabled={i === 0} onClick={() => move(i, -1)}>▲</button>
            <button className="btn" aria-label="아래로" disabled={i === order.length - 1} onClick={() => move(i, 1)}>▼</button>
            <button className="btn" onClick={() => setOrder((o) => o.filter((x) => x !== seq))}>떼기</button>
          </div>
        ))}
      </div>
      <div>
        <div className="mb-1 font-semibold">붙일 수 있는 선택 링크</div>
        {unattached.length === 0 && <div className="text-ink-2">더 붙일 것이 없습니다.</div>}
        {unattached.map((s) => (
          <div key={s.shortcut_seq} className="flex items-center gap-1 border-b border-line-soft py-1">
            <span className="flex-1">{s.label}</span>
            <button className="btn" onClick={() => setOrder((o) => [...o, s.shortcut_seq])}>붙이기</button>
          </div>
        ))}
      </div>
      <div className="flex justify-end gap-1.5">
        <button className="btn" disabled={!dirty} onClick={() => setOrder(data.selected.map((s) => s.shortcut_seq))}>되돌리기</button>
        <button className="btn btn-primary" disabled={!dirty} onClick={() => void save()}>저장</button>
      </div>
    </div>
  );
}

interface LoginRow { login_at: string; client_ip: string | null; result: string; logout_at: string | null; logout_kind: string | null }

function LoginsTab() {
  const [rows, setRows] = useState<LoginRow[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { get<{ rows: LoginRow[] }>("me/logins").then((r) => setRows(r.rows)).catch((e) => setErr(errMsg(e))); }, []);
  if (!rows) return err ? <div className="text-danger" role="alert">{err}</div> : <Loading />;
  return (
    <div>
      <DataTable<LoginRow> rows={rows} rowKey={(r, i) => `${r.login_at}:${i}`} empty="로그인 기록이 없습니다."
        columns={[
          { key: "t", header: "일시", render: (r) => fmtDateTime(r.login_at) },
          { key: "ip", header: "접속 IP", render: (r) => r.client_ip ?? "" },
          { key: "r", header: "결과", render: (r) => <Badge tone={r.result === "성공" ? "ok" : "danger"}>{r.result}</Badge> },
          { key: "k", header: "로그아웃구분", render: (r) => r.logout_kind ?? "" },
        ]} />
      <p className="mt-2 text-ink-2">내가 아닌 로그인이 있으면 정보보안팀에 알리세요.</p>
    </div>
  );
}
