// 04 용접관리가 POP 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
// P04-01 용접 패널·P04-07 PWHT 패널(registerPopPanel)은 패널을 만드는 에이전트가 이 파일에 등록을 더한다.
import { registerPopDialog } from "../panels";
import { ConsDialog } from "./ConsDialog";
import { MyQualDialog } from "./MyQualDialog";

registerPopDialog("P04-06", ConsDialog);
registerPopDialog("P04-08", MyQualDialog);
