// custom 화면의 [엑셀다운]. 대외비 이상 행이 들어 있으면(409 reason_required) 공용 사유 창을 띄우고 `_reason`을 붙여 다시 부른다.
import { ApiError, ExcelReasonDialog, download, parseReasonRequired, qs, useDialogs, type Json, type ReasonRequired } from "@plant/ui";
import { useState, type ReactNode } from "react";

export function useExcel(apiPrefix: string, cond: () => Json, fileName: string): { run: () => Promise<void>; dialog: ReactNode } {
  const { notify } = useDialogs();
  const [need, setNeed] = useState<ReasonRequired | null>(null);

  async function go(reason?: string) {
    try { await download(`${apiPrefix}/excel${qs(reason ? { ...cond(), _reason: reason } : cond())}`, fileName); }
    catch (e) {
      const r = e instanceof ApiError ? parseReasonRequired(e.code, e.status, e.body) : null;
      if (r && !reason) { setNeed(r); return; }
      if (e instanceof ApiError && e.status === 401) return;
      notify(e instanceof ApiError ? e.message : "내려받지 못했습니다.", "error");
    }
  }
  return { run: () => go(), dialog: need ? <ExcelReasonDialog info={need} onSubmit={(r) => go(r)} onClose={() => setNeed(null)} /> : null };
}
