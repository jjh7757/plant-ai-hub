// 용접 창(P04-02~05)이 같이 쓰는 읽기: 창이 열릴 때 패널 주소로 고른 이음의 카드·용접사·패널 상태를 한 번에 받는다.
// 창은 `ctx = {wo_seq, joint_seq}`로 열린다. 처리 뒤에는 `reloadMain()`으로 POP 메인을 다시 읽게 하고(패널이 따라 읽는다), 창 안에서는 `reload()`로 카드를 새로 받는다.
import { useCallback, useEffect, useState } from "react";
import { errMsg } from "../pp/ppApi";
import { getWeldPanel, type WeldPanelView } from "./weldApi";

export function ctxNum(ctx: Record<string, unknown> | undefined, key: string): number | null {
  const v = Number(ctx?.[key] ?? 0);
  return Number.isFinite(v) && v > 0 ? v : null;
}

export function useWeldScene(woSeq: number | null, jointSeq: number | null) {
  const [view, setView] = useState<WeldPanelView | null>(null);
  const [loadErr, setLoadErr] = useState("");

  const reload = useCallback(async () => {
    if (!woSeq || !jointSeq) { setLoadErr("작업지시와 이음을 고른 뒤에 여십시오."); return null; }
    try {
      const v = await getWeldPanel(woSeq, jointSeq, "모두");
      setView(v); setLoadErr("");
      return v;
    } catch (e) { setLoadErr(errMsg(e, "이음 정보를 받지 못했습니다.")); return null; }
  }, [woSeq, jointSeq]);

  useEffect(() => { void reload(); }, [reload]);
  return { view, card: view?.selected ?? null, loadErr, reload };
}
