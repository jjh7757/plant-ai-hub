// 04 PWHT가 POP 틀에 끼우는 부품 등록 (백엔드-약속 3절). `src/pop/main.tsx`가 import 한다.
import { registerPopPanel } from "../panels";
import { PwhtPanel } from "./PwhtPanel";

registerPopPanel("HT_PWHT", PwhtPanel);
