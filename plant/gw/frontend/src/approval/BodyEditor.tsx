// 03-03 본문 입력(02 7.2절): 양식 정의의 `tpl.parts`로 입력 칸을 그린다. 머리표(입력 칸), 명세표(행 더하기·지우기·합계·계산 칸 회색), 자유 본문.
// 계산 칸·합계는 미리 보이기만 하고 저장할 때 서버가 다시 계산한다. `src: "ERP"` 조각은 읽기 전용으로 BodyView가 그린다.
import { get } from "@plant/ui";
import { useEffect, useState } from "react";
import { EmpSearchBox } from "../parts/EmpSearchBox";
import { calcEval } from "./calc";
import { BodyView, fmtValue } from "./BodyView";
import type { FieldErr } from "./http";
import { RichEditor } from "./RichEditor";
import type { Body, BodyPart } from "./types";

export interface TplField { key: string; label: string; type: string; required: boolean; max_len?: number | null; decimals?: number | null; code_major?: string | null; sum: boolean; calc_expr?: string | null; amount?: boolean; default_value?: string | null; help_text?: string | null }
export interface TplPart { part_no: number; kind: string; title?: string | null; src: string; required: boolean; head_cols?: number | null; row_min?: number | null; row_max?: number | null; sum: boolean; help_text?: string | null; fields: TplField[] }
export interface Tpl { tpl_cd: string; tpl_rev: number; parts: TplPart[] }

// ---------------------------------------------------------------- 본문 JSON 만들기·맞추기

const num = (v: unknown): number | null => {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};
const emptyRow = (p: TplPart): Record<string, unknown> => Object.fromEntries(p.fields.filter((f) => !f.calc_expr).map((f) => [f.key, f.default_value ?? null]));

function emptyPart(p: TplPart): BodyPart {
  if (p.kind === "머리표") return { part_no: p.part_no, kind: p.kind, src: p.src, items: p.fields.map((f) => ({ key: f.key, label: f.label, value: f.default_value ?? null })) };
  if (p.kind === "명세표") {
    return { part_no: p.part_no, kind: p.kind, src: p.src, cols: p.fields.map((f) => ({ key: f.key, label: f.label, type: f.type, ...(f.sum ? { sum: true } : {}) })), rows: p.row_min ? Array.from({ length: p.row_min }, () => emptyRow(p)) : [] };
  }
  return { part_no: p.part_no, kind: "자유 본문", src: p.src, html: "" };
}

/** 양식 틀에 맞춰 본문을 채운다. 저장된 본문에 없는 입력 조각은 빈 조각으로 더하고, ERP 조각은 그대로 둔다. */
export function fitBody(tpl: Tpl, body: Body | null | undefined): Body {
  const given = new Map((body?.parts ?? []).map((p) => [p.part_no, p]));
  const parts: BodyPart[] = [];
  for (const tp of tpl.parts) {
    const g = given.get(tp.part_no);
    if (tp.src === "ERP") { if (g) parts.push(g); continue; }
    if (!g) { parts.push(emptyPart(tp)); continue; }
    if (tp.kind === "머리표") {
      const byKey = new Map((g.items ?? []).map((i) => [i.key, i.value]));
      parts.push({ ...g, items: tp.fields.map((f) => ({ key: f.key, label: f.label, value: byKey.get(f.key) ?? f.default_value ?? null })) });
    } else parts.push(g);
  }
  return { tpl_cd: tpl.tpl_cd, tpl_rev: tpl.tpl_rev, parts };
}

/** 결재 금액의 미리보기(02 `amount_src` 꼴 `body:{조각}:{칸}[:sum]`). 값은 서버가 정한다. */
export function previewAmount(src: string | null | undefined, tpl: Tpl, body: Body): number | null {
  const m = src ? /^body:(\d+):([A-Za-z0-9_]+)(:sum)?$/.exec(src) : null;
  if (!m) return null;
  const tp = tpl.parts.find((p) => p.part_no === Number(m[1]));
  const part = body.parts.find((p) => p.part_no === Number(m[1]));
  if (!tp || !part) return null;
  if (m[3]) return sumOf(tp, part)[m[2]] ?? 0;
  return num(part.items?.find((i) => i.key === m[2])?.value);
}

function rowCalc(tp: TplPart, row: Record<string, unknown>): Record<string, number | null> {
  const vars: Record<string, number | null> = {};
  for (const f of tp.fields) if (!f.calc_expr) vars[f.key] = num(row[f.key]);
  for (const f of tp.fields) if (f.calc_expr) {
    const r = calcEval(f.calc_expr, vars);
    vars[f.key] = r === null ? null : f.type === "금액" ? Math.round(r) : Number(r.toFixed(f.decimals ?? 0));
  }
  return vars;
}
function sumOf(tp: TplPart, part: BodyPart): Record<string, number> {
  const out: Record<string, number> = {};
  for (const f of tp.fields) if (f.sum) out[f.key] = (part.rows ?? []).reduce((a, r) => a + (rowCalc(tp, r)[f.key] ?? 0), 0);
  return out;
}

// ---------------------------------------------------------------- 칸 하나

const codeCache = new Map<string, Promise<{ code: string; name: string }[]>>();
const codesOf = (major: string) => { if (!codeCache.has(major)) codeCache.set(major, get<{ code: string; name: string }[]>(`sy/codes/${major}`)); return codeCache.get(major)!; };
let deptCache: Promise<{ dept_cd: string; dept_name: string }[]> | null = null;
const deptsOf = () => (deptCache ??= get<{ nodes: { dept_cd: string; dept_name: string }[] }>("org/tree").then((r) => r.nodes));

function Cell({ f, value, onChange, err, disabled }: { f: TplField; value: unknown; onChange: (v: unknown) => void; err?: string; disabled?: boolean }) {
  const [opts, setOpts] = useState<{ v: string; t: string }[]>([]);
  useEffect(() => {
    let live = true;
    if (f.type === "코드" && f.code_major) codesOf(f.code_major).then((r) => live && setOpts(r.map((c) => ({ v: c.code, t: c.name })))).catch(() => {});
    if (f.type === "부서") deptsOf().then((r) => live && setOpts(r.map((d) => ({ v: d.dept_cd, t: d.dept_name })))).catch(() => {});
    return () => { live = false; };
  }, [f.type, f.code_major]);
  const cls = `inp ${err ? "is-err" : ""} ${f.type === "숫자" || f.type === "금액" ? "num" : ""}`;
  const str = value === null || value === undefined ? "" : String(value);
  const ro = disabled || !!f.calc_expr;
  switch (f.type) {
    case "긴 글": return <textarea className={cls} rows={3} maxLength={f.max_len ?? undefined} value={str} disabled={ro} aria-label={f.label} onChange={(e) => onChange(e.target.value)} />;
    case "날짜": return <input type="date" className={cls} value={str} disabled={ro} aria-label={f.label} onChange={(e) => onChange(e.target.value || null)} />;
    case "체크": return <input type="checkbox" checked={value === true} disabled={ro} aria-label={f.label} onChange={(e) => onChange(e.target.checked)} />;
    case "코드": case "부서":
      return (
        <select className={cls} value={str} disabled={ro} aria-label={f.label} onChange={(e) => onChange(e.target.value || null)}>
          <option value="">선택</option>
          {opts.map((o) => <option key={o.v} value={o.v}>{o.t}</option>)}
          {str && !opts.some((o) => o.v === str) && <option value={str}>{str}</option>}
        </select>
      );
    case "사원":
      return (
        <div>
          {str && <span className="mr-2">{str}<button type="button" className="btn ml-1" onClick={() => onChange(null)} disabled={ro}>지우기</button></span>}
          {!ro && <EmpSearchBox onPick={(e) => onChange(e.emp_no)} />}
        </div>
      );
    case "숫자": case "금액":
      return <input className={cls} inputMode="decimal" value={str} disabled={ro} aria-label={f.label}
        onChange={(e) => { const t = e.target.value; if (/^-?\d*\.?\d*$/.test(t)) onChange(t === "" ? null : t); }} />;
    default: return <input className={cls} maxLength={f.max_len ?? undefined} value={str} disabled={ro} aria-label={f.label} onChange={(e) => onChange(e.target.value)} />;
  }
}

// ---------------------------------------------------------------- 본문 전체

export function BodyEditor({ tpl, body, onChange, errors, disabled }: { tpl: Tpl; body: Body; onChange: (b: Body) => void; errors: FieldErr[]; disabled?: boolean }) {
  const errOf = (no: number, key: string | null, row: number | null) => errors.filter((e) => e.part_no === no && (e.key ?? null) === key && (e.row ?? null) === row).map((e) => e.message).join(" ");
  const partErr = (no: number) => errors.filter((e) => e.part_no === no && !e.key).map((e) => e.message);
  const set = (no: number, fn: (p: BodyPart) => BodyPart) => onChange({ ...body, parts: body.parts.map((p) => (p.part_no === no ? fn(p) : p)) });

  return (
    <div className="space-y-3">
      {tpl.parts.map((tp) => {
        const part = body.parts.find((p) => p.part_no === tp.part_no);
        if (!part) return null;
        const title = tp.title || tp.kind;
        const pe = partErr(tp.part_no);
        return (
          <section key={tp.part_no} aria-label={title}>
            <div className="mb-1 flex flex-wrap items-baseline gap-2">
              <h3 className={`font-semibold ${tp.required ? "text-accent" : ""}`}>{tp.required ? "* " : ""}{title}</h3>
              {tp.help_text && <span className="text-[12px] text-ink-2">{tp.help_text}</span>}
            </div>
            {pe.map((m, i) => <div key={i} className="mb-1 text-danger" role="alert">{m}</div>)}
            {tp.src === "ERP" || disabled ? <BodyView body={{ parts: [part] }} zoomable={false} /> : tp.kind === "머리표" ? (
              <div className="grid grid-cols-1 gap-x-4 gap-y-2 border border-line bg-panel p-2 md:grid-cols-2">
                {tp.fields.map((f) => {
                  const e = errOf(tp.part_no, f.key, null);
                  const item = part.items?.find((i) => i.key === f.key);
                  return (
                    <label key={f.key} className="flex flex-col gap-1 md:flex-row md:items-start md:gap-2">
                      <span className={`lbl md:w-[120px] md:shrink-0 md:pt-[3px] ${f.required ? "req" : ""}`}>{f.label}</span>
                      <span className="min-w-0 flex-1">
                        <Cell f={f} value={item?.value} err={e} onChange={(v) => set(tp.part_no, (p) => ({ ...p, items: (p.items ?? []).map((i) => (i.key === f.key ? { ...i, value: v } : i)) }))} />
                        {e && <span className="block text-[12px] text-danger" role="alert">{e}</span>}
                        {f.help_text && <span className="block text-[12px] text-ink-2">{f.help_text}</span>}
                      </span>
                    </label>
                  );
                })}
              </div>
            ) : tp.kind === "명세표" ? (
              <SpecEditor tp={tp} part={part} errOf={errOf} onRows={(rows) => set(tp.part_no, (p) => ({ ...p, rows }))} />
            ) : (
              <>
                <RichEditor label={title} html={part.html ?? ""} invalid={!!pe.length} onChange={(html) => set(tp.part_no, (p) => ({ ...p, html }))} />
              </>
            )}
          </section>
        );
      })}
    </div>
  );
}

function SpecEditor({ tp, part, errOf, onRows }: { tp: TplPart; part: BodyPart; errOf: (no: number, key: string | null, row: number | null) => string; onRows: (rows: Record<string, unknown>[]) => void }) {
  const rows = part.rows ?? [];
  const max = tp.row_max ?? 100;
  const sums = sumOf(tp, part);
  const numeric = (f: TplField) => f.type === "숫자" || f.type === "금액";
  return (
    <div>
      <div className="overflow-x-auto border border-line bg-panel">
        <table className="w-full min-w-[640px] border-collapse">
          <thead>
            <tr className="bg-head">
              <th className="w-12 whitespace-nowrap border-b border-line px-1 py-1 text-center font-semibold">번호</th>
              {tp.fields.map((f) => <th key={f.key} scope="col" className={`whitespace-nowrap border-b border-line px-2 py-1 text-left font-semibold ${f.required ? "text-accent" : ""}`}>{f.required ? "* " : ""}{f.label}</th>)}
              <th className="w-14 border-b border-line px-1 py-1"><span className="sr-only">행 지우기</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={tp.fields.length + 2} className="px-2 py-4 text-center text-ink-2">행이 없습니다. [행 추가]를 누르세요.</td></tr>}
            {rows.map((r, i) => {
              const calc = rowCalc(tp, r);
              return (
                <tr key={i} className="border-b border-line-soft align-top">
                  <td className="px-1 py-1 text-center text-ink-2">{i + 1}</td>
                  {tp.fields.map((f) => {
                    const e = errOf(tp.part_no, f.key, i + 1);
                    return (
                      <td key={f.key} className="px-1 py-1" style={{ minWidth: numeric(f) ? 96 : 110 }}>
                        <Cell f={f} err={e} value={f.calc_expr ? (calc[f.key] ?? "") : r[f.key]}
                          onChange={(v) => onRows(rows.map((x, j) => (j === i ? { ...x, [f.key]: v } : x)))} />
                        {e && <span className="block text-[12px] text-danger" role="alert">{e}</span>}
                      </td>
                    );
                  })}
                  <td className="px-1 py-1 text-center"><button type="button" className="btn" onClick={() => onRows(rows.filter((_, j) => j !== i))} aria-label={`${i + 1}행 지우기`}>삭제</button></td>
                </tr>
              );
            })}
            {Object.keys(sums).length > 0 && (
              <tr className="bg-[#f6f1de] font-semibold">
                <td className="whitespace-nowrap px-1 py-1 text-center">합계</td>
                {tp.fields.map((f) => <td key={f.key} className={`px-2 py-1 ${numeric(f) ? "text-right" : ""}`}>{f.key in sums ? fmtValue(sums[f.key], f.type) : ""}</td>)}
                <td />
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="mt-1 flex items-center gap-2">
        <button type="button" className="btn" disabled={rows.length >= max} onClick={() => onRows([...rows, emptyRow(tp)])}>행 추가</button>
        <span className="text-[12px] text-ink-2">{rows.length}/{max}행</span>
      </div>
    </div>
  );
}
