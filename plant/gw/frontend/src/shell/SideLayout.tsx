// 왼쪽 메뉴 + 본문. 좁은 화면(md 미만)에서는 메뉴가 접히고 위의 [메뉴] 단추로 펼친다(개요 3절 "좁은 화면").
import { useEffect, useState, type ReactNode } from "react";
import { useLocation } from "react-router";

export function SideLayout({ title, nav, children }: { title: string; nav: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const { pathname, search } = useLocation();
  useEffect(() => setOpen(false), [pathname, search]);
  return (
    <div className="flex min-h-0 flex-1 flex-col md:flex-row">
      <div className="flex shrink-0 items-center gap-2 border-b border-line bg-panel px-2 py-1 md:hidden">
        <button className="btn" aria-expanded={open} aria-controls="side-nav" onClick={() => setOpen((v) => !v)}>메뉴</button>
        <span className="font-semibold">{title}</span>
      </div>
      <nav id="side-nav" aria-label={`${title} 메뉴`}
        className={`${open ? "flex" : "hidden"} max-h-[60vh] w-full shrink-0 flex-col overflow-auto border-b border-line bg-panel md:flex md:max-h-none md:w-[220px] md:border-b-0 md:border-r`}>
        {nav}
      </nav>
      <main className="min-h-0 min-w-0 flex-1 overflow-auto">{children}</main>
    </div>
  );
}

export const navItemClass = (active: boolean) =>
  `flex items-center justify-between gap-2 py-[4px] pr-2 hover:bg-head ${active ? "bg-accent-soft font-semibold text-accent" : ""}`;
