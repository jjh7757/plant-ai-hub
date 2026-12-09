// 사진 자리. ERP가 사진을 보내지 않으므로 이름의 첫 글자를 보인다(01 5.3절).
export function Avatar({ name, size = 28 }: { name: string; size?: number }) {
  return (
    <span aria-hidden="true" className="inline-flex shrink-0 items-center justify-center rounded-full bg-accent-soft font-semibold text-accent"
      style={{ width: size, height: size, fontSize: Math.round(size * 0.46) }}>
      {name.slice(0, 1)}
    </span>
  );
}
