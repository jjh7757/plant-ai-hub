// 06 추적이 POP 틀에 끼우는 부품 등록. `src/pop/main.tsx`가 import 한다.
// P06-01 LOT-추적 창: 머리 띠의 [LOT-추적] 버튼(기능 TR.POP.LOOKUP이 있는 작업자에게만 보임)이 연다.
import { registerPopDialog } from "../panels";
import { LotTraceDialog } from "./LotTraceDialog";

registerPopDialog("P06-01", LotTraceDialog);
