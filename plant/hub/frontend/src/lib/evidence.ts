// 승인 화면(H07)의 근거 표. 근거는 요청 시점의 `account.status` 결과다(01 5.1절). 에이전트 의견은 여기에 넣지 않는다(5.2절 5).
import type { Evidence } from "../api";
import { dt } from "./format";

export interface Row { label: string; value: string; warn?: boolean }

export function evidenceRows(ev: Evidence | null | undefined, employment: string | null | undefined): Row[] {
  const e = ev ?? {};
  const yesNo = (v: boolean | null | undefined) => (v == null ? "" : v ? "예" : "아니오");
  const rows: Row[] = [
    { label: "계정 있음", value: yesNo(e.exists), warn: e.exists === false },
    { label: "상태", value: e.status ?? "", warn: e.status === "잠김" },
    { label: "시스템의 상태 이름", value: e.status_raw ?? "" },
    { label: "잠긴 시각", value: dt(e.locked_at ?? null, true) },
    { label: "로그인 실패 횟수", value: e.fail_count == null ? "" : String(e.fail_count) },
    { label: "비밀번호 만료", value: dt(e.pw_expires_at ?? null) },
    { label: "외부사원", value: yesNo(e.external) },
    { label: "ERP 재직(요청 때)", value: employment ?? e.employment ?? "", warn: !!(employment ?? e.employment) && (employment ?? e.employment) !== "재직" },
  ];
  return rows.filter((r) => r.value !== "");
}
