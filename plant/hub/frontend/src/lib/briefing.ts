// 브리핑 구역(`{title, lines[], table?{columns[], rows[][]}, model?}`, bf/services.py)을 화면에 그리기 좋게 다듬는다.
// 서버가 되돌린 본문(`shown`)이 있으면 그것을, 없으면 저장된 본문(가명 토큰 그대로)을 쓴다.
import type { BriefSection, BriefingDetail } from "../api";

export interface Section { title: string; lines: string[]; columns: string[]; rows: string[][]; model: boolean }

const text = (v: unknown) => (v === null || v === undefined ? "" : typeof v === "string" ? v : String(v));

export function normalizeSections(raw: unknown): Section[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((s): s is BriefSection => !!s && typeof s === "object").map((s) => ({
    title: text(s.title),
    lines: Array.isArray(s.lines) ? s.lines.map(text) : [],
    columns: Array.isArray(s.table?.columns) ? s.table!.columns!.map(text) : [],
    rows: Array.isArray(s.table?.rows) ? s.table!.rows!.filter(Array.isArray).map((r) => r.map(text)) : [],
    // 모델이 쓴 구역은 [모델 의견] 표시를 붙인다(02 3.1절). 에이전트가 `model: true`를 단 구역만이다:
    // 대체 경로의 "[모델 의견] 모델을 쓰지 않았음(사유)" 구역은 제목만 같고 모델 글이 아니다(ops_morning compose.py)
    model: s.model === true,
  }));
}

export type View = "shown" | "stored";

export function pickSections(d: BriefingDetail, view: View): Section[] {
  if (view === "shown" && Array.isArray(d.shown)) return normalizeSections(d.shown);
  return normalizeSections(d.sections);
}

// ---- 글로 온 구역을 화면에 맞게 나눈다. 꼴이 다른 줄은 버리지 않고 `rest`로 돌려준다(에이전트의 글틀이 바뀌어도 내용이 사라지지 않게).

const MODEL_TAG = /^\[모델 의견\]\s*/;
export const plainTitle = (title: string): string => title.replace(MODEL_TAG, "") || "모델 의견";

/** 모든 줄이 번호나 붙임표로 시작하면 목록이다. */
export function listOf(lines: string[]): { kind: "ol" | "ul" | null; items: string[] } {
  const strip = (re: RegExp) => lines.map((l) => l.replace(re, ""));
  if (lines.length && lines.every((l) => /^\d+\. /.test(l))) return { kind: "ol", items: strip(/^\d+\. /) };
  if (lines.length && lines.every((l) => /^[-·] /.test(l))) return { kind: "ul", items: strip(/^[-·] /) };
  return { kind: null, items: lines };
}

export interface Cause { name: string; likelihood: string; pros: string[]; cons: string[] }

/** 경보 조사의 `원인 후보` 구역(agents/incident compose.py)을 원인마다 한 줄로 나눈다. `맞음·반대`는 예전 기록의 글이다. */
export function splitCauses(lines: string[]): { causes: Cause[]; rest: string[] } {
  const causes: Cause[] = [], rest: string[] = [];
  for (const ln of lines) {
    const head = /^\d+\. (.+) \(가능성 ([^()]+)\)$/.exec(ln);
    const why = /^· (근거|반론|맞음|반대): (.+)$/.exec(ln);
    const last = causes[causes.length - 1];
    if (head) causes.push({ name: head[1]!, likelihood: head[2]!, pros: [], cons: [] });
    else if (why && last) (["근거", "맞음"].includes(why[1]!) ? last.pros : last.cons).push(why[2]!);
    else rest.push(ln);
  }
  return { causes, rest };
}

export interface BriefFinding { level: string; area: string; text: string }

/** 아침 점검의 `상`·`중`·`하` 구역(agents/ops_morning compose.py)을 표 하나로 모은다. 한 줄이라도 꼴이 다르면 그 구역은 그대로 둔다. */
export function splitFindings(sections: Section[]): { findings: BriefFinding[]; none: boolean; rest: Section[] } {
  const findings: BriefFinding[] = [], rest: Section[] = [];
  let levels = 0, odd = false; // odd: 항목은 있는데 꼴이 달라 모으지 못했다. 이때는 없다고 하지 않는다
  for (const s of sections) {
    const rows = s.lines.map((l) => /^\d+\. \[([^\]]+)\] ([\s\S]+)$/.exec(l));
    if (!["상", "중", "하"].includes(s.title)) rest.push(s);
    else if (!s.columns.length && s.lines.length === 1 && ["없음", "해당 항목이 없습니다."].includes(s.lines[0]!)) levels++;
    else if (!s.columns.length && rows.length && rows.every(Boolean)) { levels++; for (const r of rows) findings.push({ level: s.title, area: r![1]!, text: r![2]! }); }
    else { odd = true; rest.push(s); }
  }
  return { findings, none: levels > 0 && !odd && findings.length === 0, rest };
}
