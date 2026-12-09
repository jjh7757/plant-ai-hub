// 03 자재(mt)가 POP 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
// P03-10 절단 패널·P03-07 자재투입 탭은 pp 에이전트가 이 파일에 등록을 더한다.
import { registerPopDialog } from "../panels";
import { IdTagDialog } from "./IdTagDialog";

registerPopDialog("P03-09", IdTagDialog);
