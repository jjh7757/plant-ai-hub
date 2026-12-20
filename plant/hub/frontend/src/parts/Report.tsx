// 에이전트가 올린 글의 구역과 근거 표. 아침 점검(H03)과 경보 조사(H15)가 같이 쓴다.
import type { EvidenceItem } from "../api";
import { listOf, plainTitle, type Section } from "../lib/briefing";
import { brief, dt } from "../lib/format";
import { recordLine, toolName } from "../lib/investigate";
import { stateColor } from "../lib/monitor";
import { label } from "../lib/status";
import { Badge, Block, Empty } from "./Parts";

export function Lines({ lines }: { lines: string[] }) {
  const { kind: Tag, items } = listOf(lines);
  if (Tag) return <Tag>{items.map((t, i) => <li key={i}>{t}</li>)}</Tag>;
  return <>{items.map((ln, i) => <div key={i} style={{ whiteSpace: "pre-wrap" }}>{ln}</div>)}</>;
}

const cell = (c: string) => {
  const m = /^(상|중|하)(?: \((.+)\))?$/.exec(c);
  return m ? <Badge name={m[1]}>{m[1]}{m[2] && <span className="text-ink-2"> {m[2]}</span>}</Badge> : c;
};

/** 모델이 쓴 구역에는 늘 이름표를 붙인다(02 3.1절). */
export function SectionView({ s }: { s: Section }) {
  const num = s.columns.map((_, j) => s.rows.length > 0 && s.rows.every((r) => /^(-|[\d,.]+)$/.test(r[j] ?? "")));
  return (
    <Block title={(s.title || s.model) && <>{plainTitle(s.title)}{s.model && <span className="badge src-tag ml-2 font-normal">모델 의견</span>}</>}>
      <div className="doc"><Lines lines={s.lines} /></div>
      {s.columns.length > 0 && (
        <div className="mt-1 overflow-x-auto">
          <table className="tbl">
            <thead><tr>{s.columns.map((c, i) => <th key={i} className={num[i] ? "n" : undefined}>{c}</th>)}</tr></thead>
            <tbody>{s.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={num[j] ? "n" : c.length <= 14 ? "whitespace-nowrap" : undefined}>{cell(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
    </Block>
  );
}

const ROUTE: Record<string, string> = { 보냄: "정상", 제외: "상" };

export function Evidence({ items }: { items: EvidenceItem[] }) {
  if (items.length === 0) return <Empty>근거 자료가 없습니다.</Empty>;
  return (
    <div className="overflow-x-auto">
      <table className="tbl">
        <thead><tr><th>기록</th><th>시각</th><th>내용</th><th>모델 전송</th></tr></thead>
        <tbody>
          {items.map((it) => it.available ? (
            <tr key={it.ref} title={`${it.ref}, ${it.grade_name}, ${dt(it.expires_at)}까지 보관`}>
              <td className="whitespace-nowrap">{toolName(it.tool_cd ?? "")}<div className="text-[12px] text-ink-2">{it.source_system}{it.section ? ` ${it.section}` : ""}</div></td>
              <td className="font-mono whitespace-nowrap">{recordLine(it.tool_cd ?? "", it.value)?.at}</td>
              <td className="break-all">{it.suspect && <span className="badge badge-bad mr-1">주입 의심</span>}{it.value == null ? "" : recordLine(it.tool_cd ?? "", it.value)?.text ?? brief(it.value)}</td>
              <td className="whitespace-nowrap"><i className="gf-dot" style={{ background: stateColor(ROUTE[it.route ?? ""] ?? "중") }} />{label(it.route)}</td>
            </tr>
          ) : <tr key={it.ref}><td colSpan={4} className="text-ink-2">보관 기간이 지났습니다.</td></tr>)}
        </tbody>
      </table>
    </div>
  );
}
