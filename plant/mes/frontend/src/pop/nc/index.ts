// 05 부적합 POP 화면이 틀에 끼우는 부품 등록. `src/pop/main.tsx`가 import 한다.
// 창: P05-07 부적합 발행 — 생산품목의 [부적합관리]와 검사 창의 불합격 확정(`qi/ncr.ts`의 tryOpenNcr)이 연다.
import { registerPopDialog } from "../panels";
import { NcrDialog } from "./NcrDialog";

registerPopDialog("P05-07", NcrDialog);
