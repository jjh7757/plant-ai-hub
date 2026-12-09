// 03-02 결재함 — 자리만. 설계서 해당 화면 절을 보고 이 파일을 채운다.
import { Placeholder } from "../shell/Placeholder";
import { useParams } from "react-router";
export default function BoxList() {
  const { box } = useParams();
  return <Placeholder id="03-02" name="결재함" note={`함: ${box}`} />;
}
