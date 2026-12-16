// 경보 조사의 할 일(AI 02 9.8절). 그 일을 하는 데 필요한 것만 칸으로 보인다: 물어볼 사람은 연락처, 나머지는 이름과 값(op/todo.py).
import { useState } from "react";
import type { EvidenceItem, InvestigationDetail, TodoItem, TodoPerson } from "../api";
import { brief } from "../lib/format";
import { recordLine } from "../lib/investigate";
import { please } from "../lib/polite";
import { Block } from "./Parts";

export function TodoList({ d }: { d: InvestigationDetail }) {
  const items = new Map([...d.evidence, ...d.turn_items].map((e) => [e.ref, e]));
  const mine = d.todo.filter((x) => x.acts.length === 0);  // 바로 실행하는 것은 첫 쪽에 있다
  const asks = [...new Map(d.todo.flatMap((x) => x.asks).map((a) => [a.text, a])).values()];
  const group = (title: string, xs: TodoItem[]) => xs.length > 0 && (
    <Block title={title}><ul className="todo">{xs.map((x) => <Row key={x.key} x={x} items={items} />)}</ul></Block>
  );
  return (
    <>
      {group("직접 할 일", mine.filter((x) => x.kind !== "조회"))}
      {group("이미 확인한 내용", mine.filter((x) => x.kind === "조회"))}
      {asks.length > 0 && (
        <details className="todo-raw"><summary>에이전트가 제안한 원문 {asks.length}줄 보기</summary>
          <ul>{asks.map((a) => <li key={a.text}>{a.model && "(모델 의견) "}{a.text}</li>)}</ul>
        </details>
      )}
    </>
  );
}

function Row({ x, items }: { x: TodoItem; items: Map<string, EvidenceItem> }) {
  const [open, setOpen] = useState(false);
  const refs = [...new Set([...x.people, ...x.facts].flatMap((f) => f.refs))];
  return (
    <li>
      <div className="todo-title">{please(x.title)}{x.model && <span className="badge ml-2">모델 의견</span>}</div>
      {x.people.map((p) => <Person key={p.id} p={p} />)}
      {x.facts.length > 0 && <dl className="pairs">{x.facts.map((f, i) => <div key={i}><dt>{f.label}</dt><dd>{f.text}</dd></div>)}</dl>}
      {x.notes.map((t) => <div key={t} className="todo-note">{please(t)}</div>)}
      {refs.length > 0 && <button className="link text-[12px]" aria-expanded={open} onClick={() => setOpen(!open)}>근거 기록 {refs.length}건 {open ? "닫기" : "보기"}</button>}
      {open && <div className="todo-more">{refs.map((r) => <Record key={r} e={items.get(r)} />)}</div>}
    </li>
  );
}

function Person({ p }: { p: TodoPerson }) {
  return (
    <dl className="pairs">
      <div><dt>이름</dt><dd>{p.name ? <>{p.name}<span className="text-ink-2"> {p.dept}</span></> : `${p.id} (등록된 연락처가 없습니다)`}</dd></div>
      {p.tel && <div><dt>전화</dt><dd>{p.tel}</dd></div>}
      {p.email && <div><dt>메일</dt><dd>{p.email}</dd></div>}
      {p.ask && <div><dt>물어볼 내용</dt><dd>{p.ask}</dd></div>}
    </dl>
  );
}

function Record({ e }: { e?: EvidenceItem }) {
  if (!e?.available) return <div>보관 기간이 지났습니다.</div>;
  const line = recordLine(e.tool_cd ?? "", e.value);
  return <div title={e.ref}>{line ? <><span className="mr-2 font-mono">{line.at}</span>{line.text}</> : brief(e.value)}</div>;
}
