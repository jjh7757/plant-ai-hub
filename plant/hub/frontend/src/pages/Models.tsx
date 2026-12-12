// H13 사내 모델(IT-OPS): 사내 추론 서버에 올리는 모델의 반입 기록 목록·상세, 승인·중지·폐기 (AI 04 6.4절).
// - 승인·중지·폐기는 사번이 있는 IT-OPS만, 동작마다 메일 인증번호를 다시 받는다(승인함 H07과 같은 두 단계). 어떤 동작이 가능한지는 서버가 `actions`로 준다.
// - 반입 시험이 `경고`면 승인 사유(note)가 필요하다. 중지·폐기는 사유(reason)가 필요하다. 서버가 막는 조건은 서버 메시지를 그대로 보인다.
// - kanana 계열 기록이 있으면 라이선스가 요구하는 "Powered by Kanana"를 화면 아래에 보인다.
import { get, post, useDialogs } from "@plant/ui";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import type { EvalTest, ModelDetail, ModelList, ModelRow } from "../api";
import { brief, bytes, dt } from "../lib/format";
import { useMe } from "../shell/MeContext";
import { Badge, Card, Empty, ErrorLine, Kv, PageTitle, errText, useLoad } from "../parts/Parts";

type Action = "approve" | "stop" | "retire";
const ACTION_LABEL: Record<Action, string> = { approve: "승인", stop: "중지", retire: "폐기" };

const isKanana = (m: ModelRow) => `${m.model_cd} ${m.source_repo}`.toLowerCase().includes("kanana");
const short = (h: string | null | undefined, n = 12) => (h ? (h.length > n ? `${h.slice(0, n)}…` : h) : "");
const num = (v: unknown) => (typeof v === "number" ? v : null);

function StatusBadge({ name }: { name: string }) {
  return name === "승인" ? <span className="badge badge-ok">승인</span> : <Badge name={name} />;
}

export default function Models() {
  const { cd } = useParams();
  const navigate = useNavigate();
  const list = useLoad(() => get<ModelList>("lg/models"), []);
  const rows = list.data?.models ?? [];
  return (
    <div>
      <PageTitle id="H13" title="사내 모델">
        <button className="btn" onClick={() => void list.reload()}>새로 고침</button>
      </PageTitle>
      <ErrorLine text={list.error} />
      {list.data && (
        <div className="mb-2 text-[12px] text-ink-2">
          hub.toml이 가리키는 사내 모델: <b>{list.data.local.model_cd}</b> · 사내 경로 {list.data.local.enabled ? "켬" : "끔"}({list.data.local.provider})
          <span className="ml-2">반입은 CLI(hub model intake)로만 합니다. 이 화면은 심사·승인·중지·폐기를 합니다.</span>
        </div>
      )}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-[minmax(520px,1fr)_1.2fr]">
        <Card title="반입 기록">
          {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "반입 기록이 없습니다."}</Empty> : (
            <table className="tbl">
              <thead><tr><th>model_cd</th><th>개발사·소재국</th><th>라이선스</th><th>상태</th><th>시험</th><th>신청</th><th>결정</th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.model_cd} className={`click ${r.model_cd === cd ? "sel" : ""}`} onClick={() => navigate(`/models/${encodeURIComponent(r.model_cd)}`)}>
                    <td className="whitespace-nowrap">{r.model_cd}</td>
                    <td>{r.developer ?? ""}<div className="text-[12px] text-ink-2">{r.developer_country ?? ""}</div></td>
                    <td>{r.license_name ?? ""}</td>
                    <td><StatusBadge name={r.status} /></td>
                    <td>{r.eval_result ? <Badge name={r.eval_result} /> : <span className="text-ink-2">전</span>}</td>
                    <td className="whitespace-nowrap">{r.requested_by}<div className="text-[12px] text-ink-2">{dt(r.requested_at)}</div></td>
                    <td className="whitespace-nowrap">{r.decided_by ?? ""}<div className="text-[12px] text-ink-2">{dt(r.decided_at)}</div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        {cd ? <Detail key={cd} cd={cd} onChanged={() => void list.reload()} /> : <Empty>왼쪽에서 반입 기록을 고르십시오.</Empty>}
      </div>
      {rows.some(isKanana) && (
        <footer className="mt-4 border-t border-line-soft pt-2 text-center text-[12px] text-ink-2">Powered by Kanana</footer>
      )}
    </div>
  );
}

function Detail({ cd, onChanged }: { cd: string; onChanged: () => void }) {
  const { me } = useMe();
  const { notify } = useDialogs();
  const { data: d, error, reload } = useLoad(() => get<ModelDetail>(`lg/models/${encodeURIComponent(cd)}`), [cd]);
  const [action, setAction] = useState<Action | null>(null);
  const [sentTo, setSentTo] = useState("");
  const [sent, setSent] = useState(false);
  const [code, setCode] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  if (error) return <ErrorLine text={error} />;
  if (!d) return <Empty>불러오는 중...</Empty>;

  const warn = d.eval_result === "경고";
  const needText = action === "approve" ? warn : action !== null; // 승인은 경고일 때만, 중지·폐기는 항상
  const reset = () => { setAction(null); setSent(false); setSentTo(""); setCode(""); setText(""); setErr(""); };
  const base = `lg/models/${encodeURIComponent(cd)}`;

  async function sendCode(a: Action) {
    setBusy(true); setErr("");
    try {
      const out = await post<{ sent_to?: string }>(`${base}/mfa`, { action: a });
      setAction(a); setSentTo(out?.sent_to ?? ""); setSent(true);
    } catch (e) { setErr(errText(e)); await reload(); } finally { setBusy(false); }
  }
  async function submit() {
    if (!action) return;
    setBusy(true); setErr("");
    try {
      const body = action === "approve" ? { code, note: text.trim() || undefined } : { code, reason: text.trim() };
      await post(`${base}/${action}`, body);
      notify(`${cd}을(를) ${ACTION_LABEL[action]}했습니다.${action === "approve" ? "\n사내 경로를 쓰려면 hub.toml [lg.local] enabled = true 로 바꾸고 허브를 다시 띄웁니다." : ""}`);
      reset(); await reload(); onChanged();
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }

  const files = d.upstream_files ?? [];
  const bad = files.filter((f) => !f.ok).length;
  const tests = d.eval?.tests ?? [];
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <Card title={<>{d.model_cd} <StatusBadge name={d.status} /></>} right={<button className="btn" onClick={() => void reload()}>새로 고침</button>}>
        <Kv rows={[
          ["출처 저장소", d.source_repo], ["revision", <code key="r">{d.source_revision}</code>],
          ["개발사·소재국", `${d.developer ?? ""} · ${d.developer_country ?? ""}`], ["구조", d.architecture],
          ["변환 도구", d.converter ?? "없음(원본 그대로)"],
          ["결과 파일", d.artifact_name ? `${d.artifact_name} · ${bytes(d.artifact_bytes)}` : ""],
          ["결과 파일 sha256", <code key="a">{d.artifact_sha256}</code>],
          ["신청", `${d.requested_by} · ${dt(d.requested_at, true)}`],
          ["결정", d.decided_by ? `${d.decided_by} · ${dt(d.decided_at, true)}` : ""],
          ["사유", d.reason],
        ]} />
      </Card>

      <Card title="처리">
        {me && !me.can_approve && <div className="mb-2 text-ink-2">사번이 있는 IT-OPS만 승인·중지·폐기할 수 있습니다(관리자 계정은 하지 않습니다).</div>}
        {d.actions.length === 0 && <div className="mb-2 text-ink-2">지금 할 수 있는 동작이 없습니다(신청자 본인은 승인할 수 없고, 폐기된 기록은 바꿀 수 없습니다).</div>}
        {!action && d.actions.length > 0 && (
          <div className="flex flex-wrap justify-end gap-1.5">
            {d.actions.map((a) => (
              <button key={a} className={`btn ${a === "approve" ? "btn-primary" : "btn-danger"}`} disabled={busy} onClick={() => void sendCode(a)}>
                {ACTION_LABEL[a]}: 인증번호 받기
              </button>
            ))}
          </div>
        )}
        {action && sent && (
          <div className="border border-line-soft bg-warn-soft p-2">
            <div className="mb-1 font-semibold">{ACTION_LABEL[action]}</div>
            <div className="mb-1">{sentTo ? `${sentTo}(으)로` : "등록된 메일로"} 이 동작용 인증번호를 보냈습니다.</div>
            {action === "approve" && warn && <div className="mb-1 text-danger">반입 시험 결과가 경고입니다. 승인하는 판단을 적어야 합니다.</div>}
            <label className="mb-1 grid grid-cols-[110px_1fr] items-center gap-2">
              <span className="lbl">{action === "approve" ? (warn ? "승인 사유(필수)" : "의견(선택)") : "사유(필수)"}</span>
              <input className="inp" maxLength={500} value={text} onChange={(e) => setText(e.target.value)} />
            </label>
            <label className="grid grid-cols-[110px_160px] items-center gap-2">
              <span className="lbl">인증번호</span>
              <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code" value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
            </label>
            <ErrorLine text={err} />
            <div className="mt-2 flex flex-wrap justify-end gap-1.5">
              <button className="btn" disabled={busy} onClick={reset}>취소</button>
              <button className="btn" disabled={busy} onClick={() => void sendCode(action)}>다시 보내기</button>
              <button className={`btn ${action === "approve" ? "btn-primary" : "btn-danger"}`} disabled={busy || code.length !== 6 || (needText && !text.trim())}
                onClick={() => void submit()}>{ACTION_LABEL[action]}</button>
            </div>
          </div>
        )}
        {!action && <ErrorLine text={err} />}
        <div className="mt-2 text-[12px] text-ink-2">승인은 시험 결과가 통과·경고일 때만, 신청자와 다른 사람이 합니다. 중지하면 사내 경로가 바로 멈춥니다.</div>
      </Card>

      <Card title="반입 시험" right={d.eval?.result ? <Badge name={d.eval.result} /> : undefined}>
        {!d.eval ? <Empty>시험 결과가 없습니다(hub model eval).</Empty> : (
          <>
            <div className="mb-1 text-[12px] text-ink-2">{dt(d.eval.at, true)} · 공급자 {d.eval.provider ?? ""}</div>
            <table className="tbl">
              <thead><tr><th>항목</th><th>결과</th><th>내용</th></tr></thead>
              <tbody>{tests.map((t) => <EvalRow key={t.name} t={t} />)}</tbody>
            </table>
          </>
        )}
      </Card>

      <Card title="원본 파일 해시 대조" right={<span className="text-[12px] text-ink-2">{files.length}개{bad ? ` · 불일치 ${bad}` : ""}</span>}>
        {files.length === 0 ? <Empty>원본 파일 기록이 없습니다.</Empty> : (
          <table className="tbl">
            <thead><tr><th>파일</th><th>크기</th><th>종류</th><th>기대 해시</th><th>실제 해시</th><th>대조</th></tr></thead>
            <tbody>
              {files.map((f) => {
                const actual = f.hash_kind === "git-sha1" ? f.git_sha1 ?? null : f.sha256; // 백엔드 HASH_GIT_SHA1 = "git-sha1"
                return (
                  <tr key={f.name}>
                    <td className="break-all">{f.name}</td><td className="whitespace-nowrap">{bytes(f.size)}</td><td>{f.hash_kind}</td>
                    <td><code title={f.expected}>{short(f.expected)}</code></td>
                    <td><code title={actual ?? ""}>{short(actual)}</code></td>
                    <td>{f.ok ? <span className="badge badge-ok">일치</span> : <span className="badge badge-bad">불일치</span>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <div className="mt-1 text-[12px] text-ink-2">해시 칸에 마우스를 올리면 전체가 보입니다. 반입할 때 하나라도 다르면 기록이 만들어지지 않으므로, 여기 보이는 건 모두 일치한 것입니다.</div>
      </Card>

      <Card title="라이선스">
        <Kv rows={[["라이선스", d.license_name], ["원문 sha256", <code key="l">{d.license_sha256}</code>]]} />
        <div className="mt-2 font-semibold">라이선스 판단</div>
        <div style={{ whiteSpace: "pre-wrap" }}>{d.license_note || <span className="text-ink-2">판단 글이 없습니다.</span>}</div>
      </Card>

      <Card title="상태 이력" right={<span className="text-[12px] text-ink-2">감사 기록 `모델반입`</span>}>
        {!d.history?.length ? <Empty>기록이 없습니다.</Empty> : (
          <table className="tbl">
            <thead><tr><th>순번</th><th>시각</th><th>행위자</th><th>결과</th><th>판단·사유</th></tr></thead>
            <tbody>
              {d.history.map((h) => (
                <tr key={h.seq}>
                  <td>{h.seq}</td><td className="whitespace-nowrap">{dt(h.at, true)}</td>
                  <td>{h.actor_kind} {h.actor_id ?? ""}</td><td>{h.result}</td>
                  <td style={{ whiteSpace: "pre-wrap" }}>{h.note ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

function EvalRow({ t }: { t: EvalTest }) {
  const dtl = t.detail ?? {};
  let body: string;
  if (t.name === "속도") {
    const parts = [
      num(dtl.tokens_per_sec) != null ? `${dtl.tokens_per_sec} 토큰/초` : null,
      num(dtl.ttft_ms) != null ? `첫 토큰까지 ${dtl.ttft_ms}ms` : null,
      num(dtl.elapsed_ms) != null ? `전체 ${dtl.elapsed_ms}ms` : null,
      num(dtl.output_tokens) != null ? `출력 ${dtl.output_tokens}토큰` : null,
      dtl.error ? `오류 ${brief(dtl.error)}` : null,
    ].filter(Boolean);
    body = parts.join(" · ");
  } else body = brief(t.detail);
  return (
    <tr>
      <td className="whitespace-nowrap">{t.name}</td>
      <td>{t.result === "기록" ? <span className="badge">기록</span> : <Badge name={t.result} />}</td>
      <td className="break-all">
        {body}
        {t.output && <details className="mt-1"><summary className="cursor-pointer text-ink-2">모델 응답</summary><pre className="pre">{t.output}</pre></details>}
      </td>
    </tr>
  );
}
