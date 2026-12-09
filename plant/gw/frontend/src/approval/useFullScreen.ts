// `전체화면`: 왼쪽 메뉴를 접고 본문을 넓힌다(03 5.2절). 공용 메뉴 틀(SideLayout)을 고치지 않고 그 메뉴 요소(#side-nav)를 스타일로 숨긴다.
import { useEffect, useState } from "react";

export function useFullScreen(): [boolean, () => void] {
  const [on, setOn] = useState(false);
  useEffect(() => {
    if (!on) return;
    const st = document.createElement("style");
    st.textContent = "#side-nav{display:none !important}";
    document.head.appendChild(st);
    return () => st.remove();
  }, [on]);
  return [on, () => setOn((v) => !v)];
}
