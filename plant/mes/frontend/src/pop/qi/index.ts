// 05 검사 POP 화면이 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
// 패널: P05-01 QI_POINT(⑦ 품질검사), P05-04 QI_NDE(⑥ 비파괴검사, P70), P05-06 QI_HYDRO(⑥ 수압시험, P80).
// 창: P05-02 검사 요청, P05-03 자주·순회검사 입력, P05-05 이음 판독, P05-08 입회 기록.
// P05-07(부적합 발행)은 부적합 처리 쪽이 만든다 — 등록된 창이 없으면 틀이 "준비 중"을 보이고, 검사 화면은 문구만 보인다(ncr.ts).
import { registerPopDialog, registerPopPanel } from "../panels";
import { HydroPanel } from "./HydroPanel";
import { NdePanel } from "./NdePanel";
import { NdeReadDialog } from "./NdeReadDialog";
import { PointPanel } from "./PointPanel";
import { RequestDialog } from "./RequestDialog";
import { SelfInspDialog } from "./SelfInspDialog";
import { WitnessDialog } from "./WitnessDialog";

registerPopPanel("QI_POINT", PointPanel);
registerPopPanel("QI_NDE", NdePanel);
registerPopPanel("QI_HYDRO", HydroPanel);
registerPopDialog("P05-02", RequestDialog);
registerPopDialog("P05-03", SelfInspDialog);
registerPopDialog("P05-05", NdeReadDialog);
registerPopDialog("P05-08", WitnessDialog);
