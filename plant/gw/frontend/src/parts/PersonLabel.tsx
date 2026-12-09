// 사람 표시: 사진 자리 + `이름 직급`, 아래 줄에 부서(두 줄). 배지는 뒤에 붙인다.
import type { ReactNode } from "react";
import { Avatar } from "./Avatar";

export function PersonLabel({ name, label, sub, badges, size = 28 }: {
  /** 사진 자리에 쓸 이름 */
  name: string;
  /** `이름 직급` 꼴의 표시 이름 */
  label: string;
  /** 둘째 줄(부서 등) */
  sub?: string | null;
  badges?: ReactNode;
  size?: number;
}) {
  return (
    <span className="inline-flex min-w-0 items-center gap-2">
      <Avatar name={name} size={size} />
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-1"><span className="truncate font-semibold">{label}</span>{badges}</span>
        {sub && <span className="block truncate text-[12px] text-ink-2">{sub}</span>}
      </span>
    </span>
  );
}
