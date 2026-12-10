// 자유 본문의 간단한 글 상자(03 5.3절): 굵게·기울임·밑줄·취소선·목록·제목 두 단계·인용. 그림·표·링크 단추는 없다.
// 붙여넣기는 글자만 받는다. 저장할 때 서버가 서식 허용 목록으로 한 번 더 거른다(02 7.2절).
import { useEffect, useRef } from "react";
import { fillSafe } from "./SafeHtml";

const BTNS: { label: string; title: string; cmd: string; arg?: string }[] = [
  { label: "B", title: "굵게", cmd: "bold" },
  { label: "I", title: "기울임", cmd: "italic" },
  { label: "U", title: "밑줄", cmd: "underline" },
  { label: "S", title: "취소선", cmd: "strikeThrough" },
  { label: "•", title: "목록", cmd: "insertUnorderedList" },
  { label: "1.", title: "번호 목록", cmd: "insertOrderedList" },
  { label: "제목1", title: "제목 1단계", cmd: "formatBlock", arg: "<h3>" },
  { label: "제목2", title: "제목 2단계", cmd: "formatBlock", arg: "<h4>" },
  { label: "인용", title: "인용", cmd: "formatBlock", arg: "<blockquote>" },
  { label: "본문", title: "일반 문단", cmd: "formatBlock", arg: "<p>" },
];

export function RichEditor({ html, onChange, label, invalid, disabled }: { html: string; onChange: (html: string) => void; label: string; invalid?: boolean; disabled?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const first = useRef(true);
  // 처음 한 번만 내용을 넣는다(입력 중에 다시 넣으면 커서가 튄다).
  useEffect(() => {
    if (box.current && first.current) { fillSafe(box.current, html); first.current = false; }
  }, [html]);
  const run = (cmd: string, arg?: string) => {
    box.current?.focus();
    document.execCommand(cmd, false, arg);
    onChange(box.current?.innerHTML ?? "");
  };
  return (
    <div className={`border ${invalid ? "border-danger" : "border-line"} bg-panel`}>
      {!disabled && (
        <div className="flex flex-wrap gap-1 border-b border-line-soft bg-head p-1" role="toolbar" aria-label={`${label} 서식`}>
          {BTNS.map((b) => (
            <button key={b.title} type="button" className="btn" title={b.title} aria-label={b.title} onMouseDown={(e) => e.preventDefault()} onClick={() => run(b.cmd, b.arg)}>
              {b.label}
            </button>
          ))}
        </div>
      )}
      <div ref={box} className="rich min-h-[140px] px-3 py-2 outline-none" contentEditable={!disabled} suppressContentEditableWarning role="textbox" aria-multiline="true" aria-label={label}
        onInput={() => onChange(box.current?.innerHTML ?? "")}
        onPaste={(e) => { e.preventDefault(); const t = e.clipboardData.getData("text/plain"); document.execCommand("insertText", false, t); }} />
    </div>
  );
}
