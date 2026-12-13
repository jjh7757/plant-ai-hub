// 에이전트가 올린 글의 구역과 근거 표. 아침 점검(H03)과 경보 조사(H15)가 같이 쓴다.
import { Link } from "react-router";
import type { EvidenceItem } from "../api";
import type { Section } from "../lib/briefing";
import { brief, dt } from "../lib/format";

export function SectionView({ s, first, modelNote = "모델이 쓴 글입니다. 숫자·건수·대상은 위 규칙 판정이 정답입니다." }: { s: Section; first: boolean; modelNote?: string }) {
  return (
    <div className={`mb-3 ${s.model ? "note-agent" : ""}`}>
      {first ? <h2 className="mb-1 text-[14px] font-semibold">{s.title}</h2>
        : <h3 className="mb-1 font-semibold">■ {s.title}{s.model && !s.title.includes("[모델 의견]") && <span className="badge badge-warn ml-1">[모델 의견]</span>}</h3>}
      {s.lines.map((ln, i) => <div key={i} style={{ whiteSpace: "pre-wrap" }}>{ln}</div>)}
      {s.columns.length > 0 && (
        <div className="mt-1 overflow-x-auto">
          <table className="tbl">
            <thead><tr>{s.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
            <tbody>{s.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={c.length <= 10 ? "whitespace-nowrap" : undefined}>{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {s.model && modelNote && <div className="mt-1 text-[12px] text-ink-2">{modelNote}</div>}
    </div>
  );
}

export function EvidenceTable({ items }: { items: EvidenceItem[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="tbl">
        <thead><tr><th>참조</th><th>도구</th><th>시스템·구역</th><th>경로</th><th>등급·출처</th><th>값(에이전트에게 준 값, 되돌림)</th><th>지움</th></tr></thead>
        <tbody>
          {items.map((it) => it.available ? (
            <tr key={it.ref}>
              <td className="whitespace-nowrap">{it.ref}{it.suspect && <span className="badge badge-bad ml-1">의심</span>}</td>
              <td>{it.tool_cd}</td>
              <td>{it.source_system}{it.section ? ` · ${it.section}` : ""}</td>
              <td><span className={`badge ${it.route === "보냄" ? "badge-ok" : it.route === "제외" ? "badge-bad" : "badge-warn"}`}>{it.route}</span>{it.exclude_reason ? ` ${it.exclude_reason}` : ""}</td>
              <td className="whitespace-nowrap">{it.grade_name} · {it.origin_name}</td>
              <td className="max-w-[520px] break-all text-[12px]">{it.value == null ? <span className="text-ink-2">(값 없음)</span> : brief(it.value)}</td>
              <td className="whitespace-nowrap text-[12px]">{dt(it.expires_at)}</td>
            </tr>
          ) : (
            <tr key={it.ref}><td>{it.ref}</td><td colSpan={6} className="text-ink-2">24시간이 지나 자료 보관함에서 지웠습니다.</td></tr>
          ))}
        </tbody>
      </table>
      <div className="mt-1 text-[12px] text-ink-2">원자료는 각 시스템 화면에서 직접 확인합니다. <Link className="underline" to="/ops">운영 자료</Link></div>
    </div>
  );
}
