// P06-01 LOT-추적의 순수 함수 (06 5.17절). 결과 카드 항목을 설계서의 이름·순서로 만든다.
import type { JointBase, JointCard, LookupResp, LotCard, TagPieceCard } from "./trApi";

export interface CardRow { label: string; value: string; tone?: "bad" | "warn" | "ok" }

export const DASH = "—";
const txt = (v: string | number | null | undefined): string => (v === null || v === undefined || String(v).trim() === "" ? DASH : String(v));

/** 입력 칸의 글을 서버에 보낼 번호로 만든다. 비면 null, 앞뒤 공백은 뗀다(대소문자는 서버가 맞춘다) */
export function normalizeCode(raw: string): string | null {
  const s = raw.trim();
  return s ? s : null;
}
export const MAX_CODE_LEN = 60;

const tagOrPieceOrigin = (o: TagPieceCard["origin"]): { tag: string; piece: string } => {
  if (o === null || o === undefined) return { tag: DASH, piece: DASH };
  if (typeof o === "string") return { tag: DASH, piece: txt(o) };
  const chain = (o.parent_chain ?? []).filter(Boolean);
  return { tag: txt(o.tag_no), piece: chain.length ? chain.join(" ← ") : DASH };
};

const qtyText = (qty: string | null, unit: string | null): string => (qty === null || qty === undefined ? DASH : `${qty}${unit ? ` ${unit}` : ""}`);

/** 대조 결과 글의 색: 불일치는 빨강, 해제·미대조는 노랑, 일치는 초록 */
export function verifyTone(name: string | null | undefined): CardRow["tone"] {
  const s = name ?? "";
  if (/불일치/.test(s)) return "bad";
  if (/해제|미대조|대기/.test(s)) return "warn";
  if (/일치/.test(s)) return "ok";
  return undefined;
}

function tagPieceRows(c: TagPieceCard, isPiece: boolean): CardRow[] {
  const name = [c.item_name, c.spec].filter((x) => x && String(x).trim()).join(" · ");
  const o = tagOrPieceOrigin(c.origin);
  const rows: CardRow[] = [
    { label: isPiece ? "피스 번호" : "식별표 번호", value: txt(c.no) },
    { label: "품명·규격", value: name || DASH },
    { label: "LotNo", value: txt(c.lot_no) },
    { label: "용해번호", value: txt(c.heat_no) },
  ];
  if (c.cert_no !== null && c.cert_no !== undefined) rows.push({ label: "성적서번호", value: txt(c.cert_no) });
  rows.push(
    { label: "대조 결과", value: txt(c.verify_result_name), tone: verifyTone(c.verify_result_name) },
    { label: "상태", value: txt(c.status_name) },
    { label: "남은 수량", value: qtyText(c.remain_qty, c.unit) },
    { label: "위치", value: txt(c.location) },
    { label: "원 식별표", value: o.tag },
    { label: "원 피스", value: o.piece },
    { label: "투입", value: c.input ? [c.input.wo_no && `작업지시 ${c.input.wo_no}`, c.input.result_no && `실적 ${c.input.result_no}`, c.input.input_at && c.input.input_at.replace("T", " ")].filter(Boolean).join(" · ") || DASH : DASH },
    { label: "모재로 쓰인 이음", value: c.joints?.length ? c.joints.join(", ") : DASH },
  );
  return rows;
}

function lotRows(c: LotCard): CardRow[] {
  return [
    { label: "LotNo", value: txt(c.no) },
    { label: "품명", value: txt(c.item_name) },
    { label: "상태", value: txt(c.status_name) },
    { label: "완성일", value: txt(c.done_at) },
    { label: "상위 투입 작업지시", value: txt(c.upper_wo_no) },
  ];
}

const baseText = (b: JointBase | null | undefined): string => (!b || (!b.no && !b.heat_no) ? DASH : `${txt(b.no)} (용해번호 ${txt(b.heat_no)})`);

function jointRows(c: JointCard): CardRow[] {
  const rev = c.repair_rev === null || c.repair_rev === undefined ? "" : ` · ${c.repair_rev}차`;
  const insp = c.last_insp_no ? `${c.last_insp_no}${c.last_insp_judge ? ` · ${c.last_insp_judge}` : ""}` : DASH;
  const judgeTone: CardRow["tone"] = /불합격/.test(c.last_insp_judge ?? "") ? "bad" : /미판정|대기/.test(c.last_insp_judge ?? "") ? "warn" : undefined;
  return [
    { label: "이음번호", value: txt(c.no) },
    { label: "상태·차수", value: `${txt(c.status_name)}${rev}` },
    { label: "모재 A", value: baseText(c.base_a) },
    { label: "모재 B", value: baseText(c.base_b) },
    { label: "용접사 스탬프", value: c.welders?.length ? c.welders.join(", ") : DASH },
    { label: "WPS·Rev", value: txt(c.wps) },
    { label: "최근 검사번호·판정", value: insp, tone: judgeTone },
    { label: "열린 부적합번호", value: txt(c.open_ncr_no), tone: c.open_ncr_no ? "bad" : undefined },
  ];
}

/** 결과 카드의 (이름, 값) 줄들. 5.17절의 순서와 이름 그대로 */
export function cardRows(r: LookupResp): CardRow[] {
  switch (r.kind) {
    case "식별표": return tagPieceRows(r.card, false);
    case "피스": return tagPieceRows(r.card, true);
    case "생산Lot": return lotRows(r.card);
    case "이음": return jointRows(r.card);
  }
}

/** 카드 머리에 보이는 글: "식별표 MI202611180003" */
export const cardTitle = (r: Pick<LookupResp, "kind" | "no">): string => `${r.kind} ${r.no}`;
