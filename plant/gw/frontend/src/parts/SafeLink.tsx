// 서버가 준 주소로 가는 링크. 그룹웨어 안의 경로는 화면 안에서 넘어가고, 바깥 주소는 새 탭(noopener)으로 연다.
// http(s)나 `/` 경로가 아니면 링크로 만들지 않고 글자만 보인다.
import type { ReactNode } from "react";
import { Link } from "react-router";
import { checkHref } from "../lib/format";

export function SafeLink({ href, className, children, onClick, newTab }: {
  href?: string | null; className?: string; children: ReactNode; onClick?: () => void; newTab?: boolean;
}) {
  const h = checkHref(href);
  if (!h) return <span className={className}>{children}</span>;
  if (h.internal && !newTab) return <Link to={h.href} className={className} onClick={onClick}>{children}</Link>;
  return <a href={h.href} className={className} target="_blank" rel="noopener noreferrer" onClick={onClick}>{children}</a>;
}
