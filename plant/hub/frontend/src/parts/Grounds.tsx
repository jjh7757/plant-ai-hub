// 경보 조사의 근거 자료 탭: 원인과 근거, 아닌 원인, 규칙의 판정, 아직 모르는 것. 글로 온 구역을 표로 나눈다(꼴이 다르면 글 그대로).
import type { EvidenceItem, KbReference } from "../api";
import { splitCauses, type Section } from "../lib/briefing";
import { modelCause, recordLine, referenceNote } from "../lib/investigate";
import { polite } from "../lib/polite";
import { Block } from "./Parts";
import { SectionView } from "./Report";

const MODEL = /^\(모델 의견\) /;
const bare = (l: string) => l.replace(/^[-·] /, "");
/** `이름: 설명`을 둘로. 시각이나 주소의 쌍점은 나누지 않는다. */
const pair = (l: string): [string, string] => { const m = /^([^:]{1,60}): ([\s\S]+)$/.exec(l); return m ? [m[1]!, m[2]!] : [l, ""]; };
const Opinion = () => <span className="badge ml-2 font-normal">모델 의견</span>;

/** 단계별 조사의 결론과 근거(모델 의견). 근거에는 그 기록의 시각을 붙인다. */
export function ModelCause({ s, items }: { s: Section; items: EvidenceItem[] }) {
  const c = modelCause(s.lines);
  if (!c) return <SectionView s={s} />;
  const at = new Map(items.map((e) => [e.ref, e.available ? recordLine(e.tool_cd ?? "", e.value)?.at ?? "" : ""]));
  return (
    <>
      <Block title={<>유력한 원인<Opinion /></>}>
        <dl className="pairs wide">
          <div><dt>원인</dt><dd className="text-white">{polite(c.name)}</dd></div>
          <div><dt>가능성</dt><dd>{c.likelihood}</dd></div>
          {c.target && <div><dt>조치할 대상</dt><dd>{c.target}</dd></div>}
          {c.text.length > 0 && <div><dt>설명</dt><dd>{c.text.map((t) => <p key={t} className="mb-1">{polite(t)}</p>)}</dd></div>}
          {c.notes.length > 0 && <div><dt>참고</dt><dd>{c.notes.map((t) => <p key={t}>{polite(t)}</p>)}</dd></div>}
        </dl>
      </Block>
      {c.proofs.length > 0 && (
        <Block title="근거">
          <table className="tbl"><thead><tr><th>시각</th><th>내용</th></tr></thead>
            <tbody>{c.proofs.map((p, i) => <tr key={i} title={p.ref}><td className="font-mono whitespace-nowrap">{at.get(p.ref)}</td><td>{polite(p.text)}</td></tr>)}</tbody>
          </table>
        </Block>
      )}
    </>
  );
}

/** 지식 검색에서 AI가 참고한 글(AI 16 4.5절). 허브가 저장된 카드에서 붙인 번호·제목·출처·판이고, 까닭만 AI가 적은 것이다. 없으면 그리지 않는다. */
export function References({ refs, removed }: { refs: KbReference[] | undefined; removed: number | undefined }) {
  const n = referenceNote(refs, removed);
  if (!n) return null;
  if (n.items.length === 0) return <p className="m-0 mb-4 max-w-[900px] text-ink-2" role="note">{n.removed}</p>;  // 참고한 글 없이 지운 번호만 있는 조사
  return (
    <Block title="참고한 자료">
      <table className="tbl"><tbody>{n.items.map((r) => (
        <tr key={r.key}>
          <td>
            <span className="text-white">{r.head}</span>{r.from && <span className="text-ink-2"> — {r.from}</span>}
            {r.why && <div>{polite(r.why)}</div>}
            {r.url && <div><a className="link" href={r.url} target="_blank" rel="noopener noreferrer">원문 보기</a></div>}
          </td>
        </tr>
      ))}</tbody></table>
      {n.removed && <p className="mt-2 mb-0 text-[13px] text-ink-2">{n.removed}</p>}
    </Block>
  );
}

export function Rejected({ lines }: { lines: string[] }) {
  if (lines.length === 0) return null;
  return (
    <Block title={<>검토했지만 아닌 원인<Opinion /></>}>
      <table className="tbl"><thead><tr><th className="w-[34%]">원인</th><th>아니라고 본 이유</th></tr></thead>
        <tbody>{lines.map((l) => { const [a, b] = pair(bare(l)); return <tr key={l}><td className="text-white">{a}</td><td>{b && polite(b)}</td></tr>; })}</tbody>
      </table>
    </Block>
  );
}

/** 규칙이 낸 원인 후보. 단계별 조사의 결론이 있으면(`rule`) 따로 낸 답이라고 적는다. */
export function Rules({ s, rule }: { s: Section; rule: boolean }) {
  const { causes, rest } = splitCauses(s.lines), of = s.title.replace(/^(원인 후보|규칙 판정):? ?/, "");
  const list = (xs: string[]) => xs.map((t) => <div key={t}>{polite(t)}</div>);
  return (
    <Block title={<>{rule ? "규칙으로 따로 판정한 원인" : "원인 후보"}{of && <div className="mt-1 text-[13px] font-normal text-ink-2">{of}</div>}</>}>
      {causes.length > 0 && (
        <table className="tbl"><thead><tr><th className="w-[26%]">원인</th><th>가능성</th><th>그렇게 본 이유</th><th>반대되는 사실</th></tr></thead>
          <tbody>{causes.map((c) => <tr key={c.name}><td className="text-white">{c.name}</td><td className="whitespace-nowrap">{c.likelihood}</td><td>{list(c.pros)}</td><td>{list(c.cons)}</td></tr>)}</tbody>
        </table>
      )}
      {rest.map((t) => <div key={t} className="mt-2 text-[13px] text-ink-2">{t}</div>)}
    </Block>
  );
}

export function Unknown({ lines }: { lines: string[] }) {
  if (lines.length === 0) return null;
  return (
    <Block title="아직 모르는 것">
      <table className="tbl"><thead><tr><th className="w-[34%]">항목</th><th>이유</th></tr></thead>
        <tbody>{lines.map((l) => {
          const t = bare(l), model = MODEL.test(t), [a, b] = model ? [t.replace(MODEL, ""), ""] : pair(t);
          return <tr key={l}>{b ? <><td className="text-white">{a}</td><td>{polite(b)}</td></> : <td colSpan={2}>{model ? polite(a) : a}{model && <Opinion />}</td>}</tr>;
        })}</tbody>
      </table>
    </Block>
  );
}
