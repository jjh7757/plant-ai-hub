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

/** 모델을 쓰지 않은 브리핑(대체 경로). 저장 칸 `model_used`가 정본이다. */
export const usedFallback = (d: { model_used: boolean }) => !d.model_used;
