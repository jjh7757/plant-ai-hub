// 서버가 주는 코드 목록(작업정지사유·이기방법)과 불량유형을 한 번 읽어 기억한다. 읽기에 실패하면 logic.ts의 기본 목록을 쓰고 다음에 다시 읽는다.
import { useEffect, useState } from "react";
import { getCodes, getDefectTypes, type CodeRow, type DefectTypeRow } from "./ppApi";
import { STOP_REASONS, TRANSFER_METHODS } from "./logic";

const codeCache = new Map<string, CodeRow[]>();
const pending = new Map<string, Promise<CodeRow[] | null>>();

async function loadCodes(major: string): Promise<CodeRow[] | null> {
  const hit = codeCache.get(major);
  if (hit) return hit;
  let p = pending.get(major);
  if (!p) {
    p = getCodes(major).then((r) => { codeCache.set(major, r.rows); return r.rows; }).catch(() => null).finally(() => pending.delete(major));
    pending.set(major, p);
  }
  return p;
}

/** 대분류의 소분류 목록. 읽기 전·실패 때는 `null` */
export function useCodeRows(major: string): CodeRow[] | null {
  const [rows, setRows] = useState<CodeRow[] | null>(codeCache.get(major) ?? null);
  useEffect(() => {
    let alive = true;
    void loadCodes(major).then((r) => { if (alive && r) setRows(r); });
    return () => { alive = false; };
  }, [major]);
  return rows;
}

export interface StopReason { name: string; suggest?: string }
/** 3504 작업정지사유(권하는 호출구분 포함) */
export function useStopReasons(): StopReason[] {
  const rows = useCodeRows("3504");
  return rows && rows.length ? rows.map((r) => ({ name: r.name, suggest: r.attrs?.["권하는 호출구분"] })) : STOP_REASONS;
}

/** 3513 이기방법 */
export function useTransferMethods(): string[] {
  const rows = useCodeRows("3513");
  return rows && rows.length ? rows.map((r) => r.name) : TRANSFER_METHODS;
}

/** ERP 불량유형. 읽지 못하면 `null`(창이 코드를 손으로 넣게 한다). 공정이 바뀌면 다시 읽는다. */
export function useDefectTypes(proc?: string | null): DefectTypeRow[] | null {
  const [rows, setRows] = useState<DefectTypeRow[] | null>(null);
  useEffect(() => {
    let alive = true;
    getDefectTypes(proc).then((r) => { if (alive) setRows(r.rows); }).catch(() => { if (alive) setRows(null); });
    return () => { alive = false; };
  }, [proc]);
  return rows;
}
