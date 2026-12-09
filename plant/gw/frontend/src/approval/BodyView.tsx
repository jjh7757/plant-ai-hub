// 본문 그리기(02 7.2절 본문 JSON): 머리표·명세표·자유 본문. 03-04 상신내용과 작성 화면의 미리보기가 쓴다.
import { Fragment, useState } from "react";
import { SafeHtml } from "./SafeHtml";
import type { Body, BodyPart } from "./types";

const NUMERIC = new Set(["금액", "숫자"]);

export function fmtValue(v: unknown, type?: string): string {
  if (v === null || v === undefined || v === "") return "";
  if (type === "체크" || typeof v === "boolean") return v ? "✔" : "";
  if ((type && NUMERIC.has(type)) || (!type && typeof v === "number")) {
    const n = Number(v);
    return Number.isFinite(n) ? n.toLocaleString("ko-KR", { maximumFractionDigits: 5 }) : String(v);
  }
  return String(v);
}

function Head({ part }: { part: BodyPart }) {
  const items = part.items ?? [];
  return (
    <table className="w-full border-collapse border border-line">
      <tbody>
        {Array.from({ length: Math.ceil(items.length / 2) }, (_, r) => items.slice(r * 2, r * 2 + 2)).map((pair, i) => (
          <tr key={i}>
            {pair.map((it) => (
              <Fragment key={it.key}>
                <th scope="row" className="w-[18%] border border-line bg-head px-2 py-1 text-left font-semibold">{it.label}</th>
                <td className="w-[32%] border border-line px-2 py-1">{fmtValue(it.value)}</td>
              </Fragment>
            ))}
            {pair.length === 1 && <><th className="border border-line bg-head" /><td className="border border-line" /></>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Spec({ part }: { part: BodyPart }) {
  const cols = part.cols ?? [];
  const rows = part.rows ?? [];
  const total = part.total;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[480px] border-collapse border border-line">
        <thead>
          <tr className="bg-head">
            <th className="w-12 whitespace-nowrap border border-line px-1 py-1 text-center font-semibold">번호</th>
            {cols.map((c) => <th key={c.key} scope="col" className="whitespace-nowrap border border-line px-2 py-1 font-semibold">{c.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && <tr><td colSpan={cols.length + 1} className="border border-line px-2 py-3 text-center text-ink-2">내용이 없습니다.</td></tr>}
          {rows.map((r, i) => (
            <tr key={i}>
              <td className="border border-line px-1 py-1 text-center text-ink-2">{i + 1}</td>
              {cols.map((c) => <td key={c.key} className={`border border-line px-2 py-1 ${NUMERIC.has(c.type) ? "text-right" : ""}`}>{fmtValue(r[c.key], c.type)}</td>)}
            </tr>
          ))}
          {total && (
            <tr className="bg-[#f6f1de] font-semibold">
              <td className="whitespace-nowrap border border-line px-1 py-1 text-center">합계</td>
              {cols.map((c) => <td key={c.key} className={`border border-line px-2 py-1 ${NUMERIC.has(c.type) ? "text-right" : ""}`}>{c.key in total ? fmtValue(total[c.key], c.type) : ""}</td>)}
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

/** 확대 슬라이더(03 5.4절 `상신내용`). 100%~200%. */
export function BodyView({ body, zoomable = true }: { body: Body | null; zoomable?: boolean }) {
  const [zoom, setZoom] = useState(100);
  if (!body || !Array.isArray(body.parts)) return <div className="text-ink-2">본문이 없습니다.</div>;
  return (
    <div>
      {zoomable && (
        <label className="mb-2 flex items-center justify-end gap-2 text-[12px] text-ink-2">
          확대
          <input type="range" min={100} max={200} step={10} value={zoom} aria-label="본문 확대" onChange={(e) => setZoom(Number(e.target.value))} />
          <span className="w-9 text-right">{zoom}%</span>
        </label>
      )}
      <div className="space-y-3" style={{ fontSize: `${(13 * zoom) / 100}px` }}>
        {body.parts.map((p) => (
          <div key={p.part_no}>
            {p.kind === "머리표" && <Head part={p} />}
            {p.kind === "명세표" && <Spec part={p} />}
            {p.kind === "자유 본문" && <div className="min-h-[60px] border border-line px-3 py-2"><SafeHtml html={p.html ?? ""} /></div>}
          </div>
        ))}
      </div>
    </div>
  );
}
