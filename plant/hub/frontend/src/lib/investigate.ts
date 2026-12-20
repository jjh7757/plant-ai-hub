// 단계별 조사(AI 06)의 차례와 결론을 화면에 맞게 바꾼다.
import type { CheckItem, HypoCounts, Hypothesis, InvestTurn, KbReference, LinkItem, LinkPath, ProgramCheck, Relation, WorkClaim } from "../api";

const TOOL: Record<string, string> = {
  "rec.flows": "통신 기록", "rec.logins": "로그인 기록", "rec.logs": "로그", "rec.changes": "변경 기록", "rec.processes": "프로세스 목록",
  "rec.transfers": "반출 기록", "rec.sources": "수집 현황", "rec.space": "용량 기록", "ops.alerts": "경보", "ops.history": "점검 이력", "ops.backups": "백업 결과",
  "kb.search": "지식 검색", "kb.related": "기록 확인 방법",
};
// 이름이 빈 것은 값 자체가 뜻을 말한다(차단·실패·오류)
const ARG: Record<string, string> = {
  host: "서버", src: "출발지", dst: "목적지", port: "포트", user: "계정", service: "서비스", level: "", action: "", result: "", contains: "내용", min_severity: "심각도",
  query: "검색어", area: "영역", id: "기법",
};
// 용량 기록(AI 11)은 host가 DB나 디스크 이름이고 service가 기록의 종류다
const SPACE_ARG: Record<string, string> = { host: "대상", service: "종류" };
const SPACE_KIND: Record<string, string> = { "db-log": "DB 로그", "db-tran": "끝나지 않은 작업", folder: "폴더" };
const time = (v: unknown) => String(v).slice(5, 16).replace("T", " ");

export const toolName = (tool: string): string => TOOL[tool] ?? tool;

/** 조회 조건: `{src: "app", action: "차단"}` → "출발지 app, 차단". */
export function argText(args: Record<string, unknown>, tool = ""): string {
  const space = tool === "rec.space";
  const out = Object.entries(args).filter(([k, v]) => k !== "since" && k !== "until" && v != null && v !== "")
    .map(([k, v]) => [(space && SPACE_ARG[k]) || (ARG[k] ?? k), k === "contains" ? `"${String(v)}"` : space && k === "service" ? SPACE_KIND[String(v)] ?? String(v) : String(v)].filter(Boolean).join(" "));
  const { since, until } = args;
  if (since || until) out.push(`${since ? time(since) : ""} ~ ${until ? time(until) : ""}`.trim());
  return out.join(", ");
}

const ERRORS: Record<string, string> = { tool_not_allowed: "허용되지 않은 조회", invalid_args: "잘못된 조건", too_many_calls: "횟수 초과", too_many_searches: "검색 횟수 초과",
  too_many_related: "횟수 초과", unknown_id: "찾지 않은 번호" };

export interface StepRow { turn: number; why: string; tool: string; cond: string; result: string; bad: boolean; refs: string[] }

/** 모델이 고른 조회를 차례대로 한 줄씩. 허브가 거절한 것도 남긴다. */
export function stepRows(turns: InvestTurn[]): StepRow[] {
  return turns.flatMap((t) => t.calls.map((c) => {
    const bad = c.status === "거절" || c.status === "오류";
    return {
      turn: t.turn, why: c.why, tool: toolName(c.tool ?? ""), cond: argText(c.args, c.tool ?? ""), refs: c.refs, bad,
      result: bad ? ERRORS[c.error ?? ""] ?? "조회 실패" : c.status === "완료" ? `${c.count ?? 0}건` : "미실행",
    };
  }));
}

/** 수집 기록 하나를 시각과 한 줄 글로. 모르는 모양이면 null이고 화면은 값을 그대로 보인다. */
export function recordLine(tool: string, v: unknown): { at: string; text: string } | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const r = v as Record<string, unknown>;
  const s = (k: string) => (r[k] == null ? "" : String(r[k]));
  const at = s("at") || s("occurred_at") || s("last_at");
  let count = 0;
  try { count = Number((typeof r.values === "string" ? JSON.parse(r.values) : r.values)?.count ?? 0); } catch { /* 값이 잘렸으면 횟수를 적지 않는다 */ }
  const src = s("src_name") || s("src"), dst = tool === "rec.transfers" ? s("dst") : s("dst_name") || s("dst"), times = count > 1 ? `${count}번` : "";
  const parts: Record<string, string[]> = {
    "rec.flows": [`${src} → ${dst}${s("port") && `:${s("port")}`}`, s("action"), times],
    "rec.logins": [s("user"), `${src} → ${s("host")}`, s("action"), times],
    "rec.transfers": [s("user"), `${src} → ${dst}`, s("action"), s("text")],
    "rec.logs": [s("level") === "정보" ? "" : s("level"), s("text"), times],
    "rec.changes": [s("host"), s("service"), s("action"), s("text")],
    "rec.processes": [s("host"), s("text") || s("service")],
    "rec.space": [s("host"), s("text")],
    "rec.sources": [s("host"), s("kind"), `${s("count")}건`],
    "ops.alerts": [s("severity"), s("title")],
    "ops.backups": [s("target"), s("kind"), s("result")],
    "ops.history": [s("asset"), s("check_id"), s("level_first") === s("level_last") ? s("level_last") : `${s("level_first")} → ${s("level_last")}`],
  };
  const text = parts[tool]?.filter(Boolean).join(" ");
  return text ? { at: at.slice(11, 19), text } : null;
}

export interface ModelCause { name: string; likelihood: string; target: string; text: string[]; proofs: { text: string; ref: string }[]; notes: string[] }

/** 글자 수에서 잘려 저장된 글이면 끊긴 마지막 문장을 빼고 보여 준다. 첫 문장의 괄호 안에서 끊겼으면 괄호만 뺀다. 온전한 문장이 하나도 없으면 그대로 둔다. */
export function whole(t: string): string {
  return /(…|\.{2,})$/.test(t) ? /^[\s\S]*[^.…][.!?](?=\s)/.exec(t)?.[0] ?? /^(.*[함됨임음])\([^()]*$/.exec(t)?.[1] ?? t : t;
}

/** `[모델 의견] 원인` 구역(agents/incident compose.py). 꼴이 다르면 null이고 화면은 글 그대로 보인다. */
export function modelCause(lines: string[]): ModelCause | null {
  const head = /^(.+) \(가능성 ([^()]+)\)$/.exec(lines[0] ?? "");
  if (!head) return null;
  const out: ModelCause = { name: whole(head[1]!), likelihood: head[2]!, target: "", text: [], proofs: [], notes: [] };
  for (const ln of lines.slice(1)) {
    const proof = /^· 근거: ([\s\S]+?)(?: \[([^\]\s]+)\])?$/.exec(ln);
    if (ln.startsWith("손댈 대상: ")) out.target = ln.slice(7).replace(/^-$/, "");
    else if (proof) out.proofs.push({ text: proof[1]!, ref: proof[2] ?? "" });
    else if (/^\(모델이 작성한/.test(ln)) continue; // 이름표가 같은 뜻을 말한다
    else (out.proofs.length || /^(허브가|근거가 부족해|남은 근거가)/.test(ln) ? out.notes : out.text).push(ln);
  }
  return out;
}

/** 프로그램 대조(AI 18)를 화면에 보일 글. 허브가 낮췄으면 `alert`에 까닭, `lines`는 서버마다 허브가 쓴 문장(`hosts`와 같은 차례). 칸이 없거나 서버가 없으면 null.
 *  경고에는 구성에 없는 프로그램의 이름이 이미 있으므로 그 서버의 문장은 다시 적지 않는다. */
export function programNote(c: ProgramCheck | null | undefined): { alert: string | null; lines: string[] } | null {
  if (!c || (c.hosts.length === 0 && !c.message)) return null;
  const alert = c.lowered && c.message ? c.message : null;
  const lines = c.lines ?? [];
  return { alert, lines: alert ? lines.filter((_, i) => c.hosts[i]?.state !== "밖 있음") : lines };
}

/** 참고한 자료(AI 16 4.5절)를 화면에 보일 줄. 한 줄은 `번호 제목`과 `출처 판`, 그 아래 AI가 적은 까닭, 원문 링크(https만).
 *  참고한 글도 지운 번호도 없으면 null(칸을 그리지 않는다). 참고한 글이 없고 지운 번호만 있으면 `items`가 빈 목록이다. 지운 기법 번호가 있으면 `removed`에 한 문장. */
export function referenceNote(refs: KbReference[] | null | undefined, removed?: number | null): { items: { key: string; head: string; from: string; why: string | null; url: string | null }[]; removed: string | null } | null {
  const n = removed ?? 0;
  if ((!refs || refs.length === 0) && n <= 0) return null;  // 참고한 글이 없어도 지운 번호가 있으면 그 한 문장은 보인다
  const items = (refs ?? []).map((r, i) => ({
    key: `${r.id}-${i}`, head: `${r.id} ${r.title}`, from: [r.source, r.version].filter(Boolean).join(" "),
    why: r.why?.trim() || null, url: r.url && /^https:\/\//.test(r.url) ? r.url : null,
  }));
  return { items, removed: n > 0 ? `결론에 적은 기법 번호 ${n}개는 조사에서 본 자료에 없어 허브가 지웠습니다.` : null };
}

/** 가설 하나의 확인 요약: `봤음 n · 비어 있음 n · 안 봄 n · 볼 수 없음 n`(볼 수 없음 = 수집 안 함 + 모름). 차단만은 있을 때만 덧붙인다. 허브가 조사 기록에 쓰는 글과 같다. */
export const checkSummary = (c: HypoCounts): string =>
  `봤음 ${c.seen} · 비어 있음 ${c.empty} · 안 봄 ${c.unseen} · 볼 수 없음 ${c.unseeable}${c.blocked_only > 0 ? ` · 차단만 ${c.blocked_only}` : ""}`;

/** 가설과 확인(AI 19 6절)을 화면에 보일 줄. 가설이 없으면 null(칸을 그리지 않는다). 항목은 가설 번호별로 묶고, 보지 않은 것이 있으면 `gaps`에 한 문장. */
export function hypothesisNote(d: { hypotheses?: Hypothesis[] | null; checklist?: CheckItem[] | null; check_gaps?: number | null; rejected_unchecked?: string[] | null }): {
  rows: { id: string; nature: string; name: string; cardText: string | null; verdict: string; summary: string; why: string; items: CheckItem[]; unchecked: boolean }[]; gaps: string | null;
} | null {
  const hs = d.hypotheses ?? [];
  if (hs.length === 0) return null;
  const none = new Set(d.rejected_unchecked ?? []), n = d.check_gaps ?? 0;
  return {
    rows: hs.map((h) => ({ id: h.id, nature: h.nature ?? "-", name: h.name, cardText: h.card ? `카드 ${h.card}` : null, verdict: h.verdict, summary: checkSummary(h.counts), why: h.why, items: (d.checklist ?? []).filter((x) => x.hypothesis === h.id).map((x) => ({ ...x, record: x.record ?? "우리 기록 없음" })), unchecked: none.has(h.id) })),
    gaps: n > 0 ? `채택한 가설의 확인 목록에 아직 보지 않은 항목이 ${n}개 있습니다.` : null,
  };
}

/** 마지막 결론의 성격(허브가 저장한 값). 없으면 null. */
export const lastNature = (turns: InvestTurn[]): string | null => {
  for (let i = turns.length - 1; i >= 0; i--) { const c = turns[i]!.conclusion; if (c) return c.nature ?? null; }
  return null;
};

/** 앞 경보와의 관계(AI 20 6절)를 화면에 보일 줄. 후보가 없으면 null. 길 위의 기록 요약은 가설과 같은 글이다. 항목은 경보 번호별로 묶는다. */
export function relationNote(d: { relations?: Relation[] | null; link_paths?: LinkPath[] | null; link_gaps?: number | null }): {
  rows: { alert: number; verdict: string; refs: string; summary: string; why: string; route: string; routes: string[]; items: LinkItem[] }[]; gaps: string | null;
} | null {
  const rs = d.relations ?? [];
  if (rs.length === 0) return null;
  const n = d.link_gaps ?? 0;
  return {
    rows: rs.map((r) => {
      const p = (d.link_paths ?? []).find((x) => x.alert === r.alert);
      return { alert: r.alert, verdict: r.verdict, refs: r.refs.join(", "), summary: checkSummary(r.counts), why: r.why, route: r.from && r.to ? `${r.from}에서 ${r.to}까지` : "", routes: (p?.paths ?? []).map((x) => x.join(" → ")), items: p?.items ?? [] };
    }),
    gaps: n > 0 ? `앞 경보와의 길에서 보지 않은 기록이 ${n}개 있습니다.` : null,
  };
}

/** 허브가 결론을 목록·시스템 구성과 맞춘 결과(AI 17·18). 글은 허브가 쓴 것이다. 허브가 가능성을 낮췄거나 확인되지 않은 것은 `warns`(근거 원인 탭 원인 바로 아래 경고), 나머지는 `infos`(근거 자료 탭). */
export function hubChecks(d: { work_claim?: WorkClaim | null; program_check?: ProgramCheck | null }): { warns: string[]; infos: string[] } {
  const warns: string[] = [], infos: string[] = [];
  const w = d.work_claim;
  if (w) (w.state === "확인" ? infos : warns).push(w.message);
  const n = programNote(d.program_check);
  if (n) {
    if (n.alert) warns.push(n.alert);
    if (n.lines.length > 0) infos.push(`허브가 시스템 구성과 견준 결과입니다. ${n.lines.join(" ")}`);
  }
  return { warns, infos };
}
