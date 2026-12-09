// 자유 본문 그리기. 서버가 이미 거른 HTML이지만 화면도 그대로 넣지 않는다(03 5.4절, 02 7.2절).
// HTML을 파싱해 허용 태그(서버 목록과 같다)만 React 요소로 다시 만든다. 속성은 하나도 옮기지 않고, 그 밖의 태그는 글자만 남긴다.
// 그래서 `dangerouslySetInnerHTML`을 쓰지 않는다.
import { createElement, type ReactNode } from "react";

const ALLOWED = new Set(["p", "br", "strong", "b", "em", "i", "u", "s", "ul", "ol", "li", "h3", "h4", "blockquote"]);
/** 내용째 버리는 태그(서버와 같은 뜻). 글자가 화면에 새지 않게 한다. */
const DROP = new Set(["script", "style", "iframe", "object", "embed", "template", "noscript", "textarea", "select", "button", "svg", "math", "title", "head"]);

function walk(node: Node, key: string): ReactNode {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent;
  if (node.nodeType !== Node.ELEMENT_NODE) return null;
  const el = node as Element;
  const tag = el.tagName.toLowerCase();
  if (DROP.has(tag)) return null;
  const kids = Array.from(el.childNodes).map((c, i) => walk(c, `${key}.${i}`));
  if (tag === "br") return createElement("br", { key });
  if (!ALLOWED.has(tag)) return createElement("span", { key }, kids);
  return createElement(tag, { key }, kids);
}

export function SafeHtml({ html, className }: { html: string; className?: string }) {
  // DOMParser는 스크립트를 실행하지 않고 이미지를 내려받지 않는다.
  const doc = new DOMParser().parseFromString(html || "", "text/html");
  return <div className={`rich ${className ?? ""}`}>{Array.from(doc.body.childNodes).map((c, i) => walk(c, String(i)))}</div>;
}

/** 편집 칸에 처음 내용을 넣는다. `innerHTML`로 넣지 않고 허용 태그만 DOM으로 다시 만든다. */
export function fillSafe(target: HTMLElement, html: string): void {
  const doc = new DOMParser().parseFromString(html || "", "text/html");
  const build = (node: Node): Node | null => {
    if (node.nodeType === Node.TEXT_NODE) return document.createTextNode(node.textContent ?? "");
    if (node.nodeType !== Node.ELEMENT_NODE) return null;
    const tag = (node as Element).tagName.toLowerCase();
    if (DROP.has(tag)) return null;
    const out = ALLOWED.has(tag) ? document.createElement(tag) : document.createElement("span");
    node.childNodes.forEach((c) => { const b = build(c); if (b) out.appendChild(b); });
    return out;
  };
  target.replaceChildren();
  doc.body.childNodes.forEach((c) => { const b = build(c); if (b) target.appendChild(b); });
}
