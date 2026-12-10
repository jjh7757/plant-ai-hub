// 공용 화면 틀로 그릴 수 없는 화면(화면 정의의 kind === "custom")의 컴포넌트를 등록하는 자리.
// 화면 정의의 `component` 이름과 같은 이름으로 등록한다. 컴포넌트는 { def, auth, apiPrefix, docId }를 받는다.
//
//   import { registerScreen, type CustomScreenProps } from "@plant/ui";
//   import { WorkOrderBoard } from "./WorkOrderBoard";
//   registerScreen("WorkOrderBoard", (p: CustomScreenProps) => <WorkOrderBoard {...p} />);
//
// 화면을 만드는 쪽이 이 폴더에 파일을 더하고 아래에 등록 한 줄을 더한다.
import { registerScreen } from "@plant/ui";
import { TrGraph } from "./TrGraph";

registerScreen("TrGraph", TrGraph); // 06-03 계보도
