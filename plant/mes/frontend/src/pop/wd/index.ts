// 04 용접관리가 POP 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
// 패널: P04-01 WD_WELD(⑥ 작업조건, 공정 P50). 창: P04-02 취부, P04-03 패스, P04-04 용접 완료, P04-05 보수 준비, P04-06 용접재료, P04-08 내 자격.
// P04-07 PWHT 패널(HT_PWHT)은 `../ht/`가 등록한다.
import { registerPopDialog, registerPopPanel } from "../panels";
import { CompleteDialog } from "./CompleteDialog";
import { ConsDialog } from "./ConsDialog";
import { FitupDialog } from "./FitupDialog";
import { MyQualDialog } from "./MyQualDialog";
import { PassDialog } from "./PassDialog";
import { RepairPrepDialog } from "./RepairPrepDialog";
import { WeldPanel } from "./WeldPanel";

registerPopPanel("WD_WELD", WeldPanel);
registerPopDialog("P04-02", FitupDialog);
registerPopDialog("P04-03", PassDialog);
registerPopDialog("P04-04", CompleteDialog);
registerPopDialog("P04-05", RepairPrepDialog);
registerPopDialog("P04-06", ConsDialog);
registerPopDialog("P04-08", MyQualDialog);
