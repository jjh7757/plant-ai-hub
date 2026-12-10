// 머리 띠 이름 옆의 부재 배지(01 5.6절, 02 5.6절). 내용은 `GET me`의 `absence`(02가 정한 문구)다.
import { useGwData } from "./GwData";

export function AbsenceBadgeSlot() {
  const { absence } = useGwData();
  if (!absence) return null;
  return (
    <span className="hidden max-w-[16em] truncate rounded-sm bg-warn-soft px-1.5 text-[11px] leading-[16px] text-[#8a5a00] sm:inline-block" title={absence.text}>
      {absence.text}
    </span>
  );
}
