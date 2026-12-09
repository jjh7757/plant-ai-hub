// 03-03 새 결재 작성 — 자리만. 설계서 해당 화면 절을 보고 이 파일을 채운다.
import { Placeholder } from "../shell/Placeholder";
import { useParams } from "react-router";
export default function Compose() {
  const { docSeq, draftNo } = useParams(); // draftNo가 있으면 ERP 연동 작성(토큰은 shell/stash.ts의 readComposeToken)
  return <Placeholder id="03-03" name="새 결재 작성" note={draftNo ? `연동 작성 건 ${draftNo}` : docSeq ? `임시저장 문서 ${docSeq}` : undefined} />;
}
