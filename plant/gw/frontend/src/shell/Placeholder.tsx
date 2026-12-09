// 아직 만들지 않은 화면의 자리. 화면 ID와 이름만 보인다. 채울 때는 src/pages/{화면ID}.tsx 파일 하나만 고친다.
export function Placeholder({ id, name, note }: { id: string; name: string; note?: string }) {
  return (
    <div className="p-6" data-screen={id}>
      <div className="mb-1 text-[11px] text-ink-2">{id}</div>
      <h1 className="mb-3 text-[16px] font-semibold">{name}</h1>
      <div className="panel border-dashed p-4 text-ink-2">아직 만들지 않은 화면입니다.{note ? ` ${note}` : ""}</div>
    </div>
  );
}
