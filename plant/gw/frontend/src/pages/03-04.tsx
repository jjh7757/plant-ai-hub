// 03-04 문서 보기 — 자리만. 설계서 해당 화면 절을 보고 이 파일을 채운다.
import { Placeholder } from "../shell/Placeholder";
import { useParams } from "react-router";
export default function DocView() {
  const { docId } = useParams();
  return <Placeholder id="03-04" name="문서 보기" note={`결재 문서 ID ${docId}`} />;
}
