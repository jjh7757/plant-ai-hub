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
import { Badge, Block, Empty, ErrorLine, Info, Kv, PageTitle, Refresh, errText, useLoad } from "../parts/Parts";

type Action = "approve" | "stop" | "retire";
const ACTION_LABEL: Record<Action, string> = { approve: "승인", stop: "중지", retire: "폐기" };

const isKanana = (m: ModelRow) => `${m.model_cd} ${m.source_repo}`.toLowerCase().includes("kanana");
const short = (h: string | null | undefined, n = 12) => (h ? (h.length > n ? `${h.slice(0, n)}…` : h) : "");
const num = (v: unknown) => (typeof v === "number" ? v : null);

/** kanana 계열의 라이선스가 요구하는 표시 */
const Powered = () => <footer className="mt-10 text-[12px] text-ink-2">Powered by Kanana</footer>;

export default function Models() {
  const { cd } = useParams();
  return cd ? <Detail key={cd} cd={cd} /> : <List />;
}

function List() {
  const navigate = useNavigate();
  const list = useLoad(() => get<ModelList>("lg/models"), []);
  const rows = list.data?.models ?? [];
  const local = list.data?.local;
  return (
    <div>
      <PageTitle title="사내 모델"><Refresh onClick={() => void list.reload()} /></PageTitle>
      <ErrorLine text={list.error} />
      {local && <Info rows={[["사내 모델 사용", local.enabled ? "사용" : "중지"], ["지정 모델", local.model_cd]]} />}
      {rows.length === 0 ? <Empty>{list.loading ? "불러오는 중..." : "반입 기록이 없습니다."}</Empty> : (
        <table className="tbl">
          <thead><tr><th>모델</th><th>개발사</th><th>상태</th><th>반입 시험</th><th>신청</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.model_cd} className="click" onClick={() => navigate(`/models/${encodeURIComponent(r.model_cd)}`)}>
                <td className="whitespace-nowrap">{r.model_cd}</td><td>{r.developer}</td>
                <td><Badge name={r.status} /></td><td>{r.eval_result ? <Badge name={r.eval_result} /> : <span className="text-ink-2">미실시</span>}</td>
                <td className="whitespace-nowrap">{r.requested_by} <span className="text-ink-2">{dt(r.requested_at)}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {rows.some(isKanana) && <Powered />}
    </div>
  );
}

function Detail({ cd }: { cd: string }) {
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
      reset(); await reload();
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  }

  const files = d.upstream_files ?? [];
  const tests = d.eval?.tests ?? [];
  return (
    <div>
      <PageTitle title={d.model_cd} state={<Badge name={d.status} />}><Refresh onClick={() => void reload()} /></PageTitle>
      <Info rows={[
        ["개발사", d.developer], ["소재국", d.developer_country], ["라이선스", d.license_name],
        ["결정", d.decided_by ? `${d.decided_by} ${dt(d.decided_at)}` : ""],
      ]} />
      <div className="split">
        <div className="min-w-0">
          <Block title="반입 시험" right={d.eval && <span className="text-[12px] text-ink-2">{[dt(d.eval.at), d.eval.provider].filter(Boolean).join(", ")}</span>}>
            {!d.eval ? <Empty>아직 시험하지 않았습니다.</Empty> : (
              <table className="tbl">
                <thead><tr><th>항목</th><th>결과</th><th>내용</th></tr></thead>
                <tbody>{tests.map((t) => <EvalRow key={t.name} t={t} />)}</tbody>
              </table>
            )}
          </Block>

          <Block title="라이선스 판단">
            <div className="doc" style={{ whiteSpace: "pre-wrap" }}>{d.license_note || <span className="text-ink-2">작성된 내용이 없습니다.</span>}</div>
          </Block>

          <details className="mt-8">
            <summary>파일과 이력</summary>
          <Block title="파일" className="mt-4">
            <Kv rows={[
              ["출처 저장소", d.source_repo], ["리비전", <code key="r">{d.source_revision}</code>], ["구조", d.architecture], ["변환 도구", d.converter ?? "미사용"],
              ["결과 파일", d.artifact_name ? `${d.artifact_name}, ${bytes(d.artifact_bytes)}` : ""],
              ["sha256", d.artifact_sha256 && <code key="a">{d.artifact_sha256}</code>],
            ]} />
            {files.length > 0 && (
              <div className="mt-4 overflow-x-auto">
                <table className="tbl">
                  <thead><tr><th>원본 파일</th><th className="n">크기</th><th>해시</th><th>기대한 값</th><th>실제 값</th><th>대조</th></tr></thead>
                  <tbody>
                    {files.map((f) => {
                      const actual = f.hash_kind === "git-sha1" ? f.git_sha1 ?? null : f.sha256; // 백엔드 HASH_GIT_SHA1 = "git-sha1"
                      return (
                        <tr key={f.name}>
                          <td className="break-all">{f.name}</td><td className="n">{bytes(f.size)}</td><td className="whitespace-nowrap">{f.hash_kind}</td>
                          <td><code title={f.expected}>{short(f.expected)}</code></td>
                          <td><code title={actual ?? ""}>{short(actual)}</code></td>
                          <td><Badge name={f.ok ? "성공" : "실패"}>{f.ok ? "일치" : "불일치"}</Badge></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Block>
          <Block title="이력">
            {!d.history?.length ? <Empty>이력이 없습니다.</Empty> : (
              <table className="tbl">
                <thead><tr><th>시각</th><th>담당자</th><th>결과</th><th>사유</th></tr></thead>
                <tbody>
                  {d.history.map((h) => (
                    <tr key={h.seq}><td className="t">{dt(h.at, true)}</td><td className="whitespace-nowrap">{h.actor_kind} {h.actor_id ?? ""}</td><td>{h.result}</td><td style={{ whiteSpace: "pre-wrap" }}>{h.note ?? ""}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </Block>
          </details>
        </div>

        <aside>
          <Block title="처리">
            {me && !me.can_approve ? <div className="text-ink-2">사번이 있는 IT 운영 담당만 처리할 수 있습니다.</div>
              : d.actions.length === 0 && <div className="text-ink-2">처리할 항목이 없습니다.{d.status !== "폐기" && " 신청한 사람은 승인할 수 없습니다."}</div>}
            {!action && d.actions.length > 0 && (
              <div className="flex flex-col gap-2">
                {d.actions.map((a) => (
                  <button key={a} className={`btn ${a === "approve" ? "btn-primary" : "btn-danger"}`} disabled={busy} onClick={() => void sendCode(a)}>{ACTION_LABEL[a]} 인증번호 받기</button>
                ))}
              </div>
            )}
            {action && sent && (
              <>
                {action === "approve" && warn && <div className="mb-3 text-danger">반입 시험 결과가 경고입니다.</div>}
                <label className="fld mb-3"><span>{action === "approve" && !warn ? "의견(선택)" : `${ACTION_LABEL[action]} 사유`}</span>
                  <textarea className="inp" rows={2} maxLength={500} value={text} onChange={(e) => setText(e.target.value)} />
                </label>
                <label className="fld"><span>인증번호</span>
                  <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
                </label>
                <div className="mt-1 mb-3 text-[12px] text-ink-2">{sentTo || "등록된 메일"}로 보냈습니다. <button type="button" className="link cursor-pointer" disabled={busy} onClick={() => void sendCode(action)}>다시 보내기</button></div>
                <ErrorLine text={err} />
                <div className="flex gap-2">
                  <button className={`btn flex-1 ${action === "approve" ? "btn-primary" : "btn-danger"}`} disabled={busy || code.length !== 6 || (needText && !text.trim())}
                    onClick={() => void submit()}>{ACTION_LABEL[action]}</button>
                  <button className="btn" disabled={busy} onClick={reset}>취소</button>
                </div>
              </>
            )}
            {!action && err && <div className="mt-3"><ErrorLine text={err} /></div>}
          </Block>
          {d.reason && <Block title="결정 사유"><div style={{ whiteSpace: "pre-wrap" }}>{d.reason}</div></Block>}
        </aside>
      </div>
      {isKanana(d) && <Powered />}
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
    body = parts.join(", ");
  } else body = brief(t.detail);
  return (
    <tr>
      <td className="whitespace-nowrap">{t.name}</td>
      <td>{t.result === "기록" ? <span className="text-ink-2">기록</span> : <Badge name={t.result} />}</td>
      <td className="break-all">
        {body}
        {t.output && <details className="mt-1"><summary>모델 응답</summary><pre className="pre mt-2">{t.output}</pre></details>}
      </td>
    </tr>
  );
}
