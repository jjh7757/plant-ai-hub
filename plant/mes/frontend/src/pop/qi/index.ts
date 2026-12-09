// 05 검사 POP 화면이 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
// 패널: P05-01 QI_POINT(⑦ 품질검사). 창: P05-02 검사 요청, P05-08 입회 기록.
// P05-03(자주·순회검사 입력)·P05-07(부적합 발행)·QI_NDE·QI_HYDRO는 백엔드가 아직 없어 이 폴더에 없다(등록된 창이 없으면 틀이 "준비 중"을 보인다).
import { registerPopDialog, registerPopPanel } from "../panels";
import { PointPanel } from "./PointPanel";
import { RequestDialog } from "./RequestDialog";
import { WitnessDialog } from "./WitnessDialog";

registerPopPanel("QI_POINT", PointPanel);
registerPopDialog("P05-02", RequestDialog);
registerPopDialog("P05-08", WitnessDialog);
