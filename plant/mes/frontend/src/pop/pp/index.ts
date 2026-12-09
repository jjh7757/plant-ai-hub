// 03 POP 실적(pp)이 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
// 패널: ①~⑤(PP_CREW·PP_SHIFT·PP_WORKERS·PP_OPEN·PP_ITEM)와 ⑥ 자리의 PP_CUT. 탭: P03-06·07·08. 창: P03-02~05·10(투입 모드)·11.
import { registerPopDialog, registerPopPanel, registerPopTab } from "../panels";
import { CallDialog } from "./CallDialog";
import { CutDialog, CutPanel } from "./CutPanel";
import { EditDialog } from "./EditDialog";
import { HistoryTab } from "./HistoryTab";
import { InputTab } from "./InputTab";
import { CrewPanel, ItemPanel, OpenPanel, ShiftPanel, WorkersPanel } from "./MainPanels";
import { ResultTab } from "./ResultTab";
import { SelectWoDialog } from "./SelectWoDialog";
import { StopDialog } from "./StopDialog";
import { WorkersDialog } from "./WorkersDialog";

registerPopPanel("PP_CREW", CrewPanel);
registerPopPanel("PP_SHIFT", ShiftPanel);
registerPopPanel("PP_WORKERS", WorkersPanel);
registerPopPanel("PP_OPEN", OpenPanel);
registerPopPanel("PP_ITEM", ItemPanel);
registerPopPanel("PP_CUT", CutPanel);

registerPopTab("P03-06", { label: "실적등록", component: ResultTab, order: 1 });
registerPopTab("P03-07", { label: "자재투입", component: InputTab, order: 2 });
registerPopTab("P03-08", { label: "작업이력", component: HistoryTab, order: 3 });

registerPopDialog("P03-02", SelectWoDialog);
registerPopDialog("P03-03", WorkersDialog);
registerPopDialog("P03-04", StopDialog);
registerPopDialog("P03-05", CallDialog);
registerPopDialog("P03-10", CutDialog);
registerPopDialog("P03-11", EditDialog);
