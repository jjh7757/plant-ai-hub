// 결재 문서의 상태 배지(개요 4.3절). 글자는 서버가 준 `status_badge` 그대로 보이고 색만 고른다.
import { Badge, type BadgeTone } from "./Badge";

const TONES: Record<string, BadgeTone> = {
  결재대기: "info", 결재진행: "ok", 결재보류: "warn", 협조진행중: "info",
  완료: "neutral", 반려: "danger", 회수: "neutral", 임시저장: "neutral", 만료: "danger",
};

export const statusTone = (s: string): BadgeTone => TONES[s] ?? "neutral";

export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={statusTone(status)}>{status}</Badge>;
}
