// 승인 화면(H07)의 근거 표. 근거는 요청 시점의 `account.status` 결과다(01 5.1절). 에이전트 의견은 여기에 넣지 않는다(5.2절 5).
import type { Evidence } from "../api";
import { dt } from "./format";
import { label } from "./status";

export interface Row { label: string; value: string; warn?: boolean }

export function evidenceRows(ev: Evidence | null | undefined, employment: string | null | undefined): Row[] {
  const e = ev ?? {};
  const rows: Row[] = [
    { label: "계정", value: e.exists === false ? "등록되지 않은 계정입니다" : "", warn: e.exists === false },
    { label: "계정 상태", value: label(e.status), warn: e.status === "잠김" },
    { label: "잠긴 시각", value: dt(e.locked_at ?? null, true) },
    { label: "로그인 실패", value: e.fail_count == null ? "" : `${e.fail_count}회` },
    { label: "구분", value: e.external ? "외부 사원" : "" },
    { label: "재직 상태", value: employment ?? e.employment ?? "", warn: !!(employment ?? e.employment) && (employment ?? e.employment) !== "재직" },
  ];
  return rows.filter((r) => r.value !== "");
}
