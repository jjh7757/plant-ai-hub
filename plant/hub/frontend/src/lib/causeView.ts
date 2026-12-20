// 경보 조사 화면의 `근거 원인` 탭 글(설계 29번 3.1절). 화면이 글을 지어내지 않는다: 이미 내려오는 자료에서 줄을 고를 뿐이다.
import type { EvidenceItem } from "../api";
import type { Cause } from "./briefing";
import { recordLine, type ModelCause } from "./investigate";
import { polite } from "./polite";

/** 원인 아래 설명 문단들. 모델 원인 구역의 설명 줄이 있으면 그것, 없으면 규칙 판정 구역에서 첫 원인의 근거 줄. 둘 다 없으면 빈 목록. */
export function causeParagraphs(model: ModelCause | null, rules: Cause[]): string[] {
  const lines = model ? model.text : rules[0]?.pros ?? [];
  return lines.map((t) => polite(t)).filter(Boolean);
}

export interface Observation { key: string; at: string; text: string }

/** 원인이 인용한 근거 기록: 시각(근거 기록에서 찾은 것)과 모델이 적은 한 줄. */
export function observations(model: ModelCause | null, items: EvidenceItem[]): Observation[] {
  if (!model) return [];
  const at = new Map(items.map((e) => [e.ref, e.available ? recordLine(e.tool_cd ?? "", e.value)?.at ?? "" : ""]));
  return model.proofs.map((p, i) => ({ key: `${p.ref}-${i}`, at: at.get(p.ref) ?? "", text: polite(p.text) }));
}
