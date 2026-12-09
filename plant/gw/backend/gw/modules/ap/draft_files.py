"""03-03 첨부 올리기·지우기 (그룹웨어 03 5.3절 `첨부파일`, 7.1절 "첨부", 8.4절).

- 올리기: 기안자 본인, 임시저장 문서만. 묶음은 첫 파일을 올릴 때 만든다(문서 행이 없으면 임시저장을 먼저 한다). 등급·출처 = 문서의 것.
  01 `attach_put(묶음, files, 문서 등급, 출처, '03', 'ap_doc', doc_seq)`가 확장자·크기·등급을 검사한다.
- 지우기: 기안자가 더한 파일만(ERP 사본은 지울 수 없다). 삭제 표시만 한다(01 `attach_delete`).
- 상신된 문서의 첨부는 지우는 길이 없다(8.4절 "상신 뒤 내용 바꾸기"): 임시저장이 아니면 `Conflict`.
- 문서 판(`row_ver`)은 올리지 않는다. 첨부를 올려도 화면이 쥔 판이 낡지 않는다(저장·상신의 동시 처리 막기는 본문 저장이 한다).
- 커밋하지 않는다.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.core import attach_delete, attach_list, attach_put, emp_of_user

from .models import ApDoc
from .util import C, ST_DRAFT, S, get_doc


def _mine(s: Session, doc_seq: int, user_seq: int):
    doc = get_doc(s, doc_seq, lock=True)
    emp = emp_of_user(user_seq, session=s)
    if emp is None or doc.drafter_emp_no != emp:
        raise NotFound("문서를 찾을 수 없습니다.")  # 남의 임시저장은 있는지도 알리지 않는다(4.8절)
    if doc.status != C("3501", ST_DRAFT, s):
        raise Conflict("임시저장 문서만 첨부를 바꿀 수 있습니다. 상신된 문서의 첨부는 지울 수도 더할 수도 없습니다.")
    return doc


def draft_guard(doc_seq: int, user_seq: int, *, session: Session | None = None) -> None:
    """임시저장 주소(`drafts/{doc_seq}/…`)의 앞 막음: 내부 키는 기안자 본인만 쓴다(4.8절). 없는 문서와 남의 문서에 같은 `NotFound`를 주어
    서비스가 `Forbidden`으로 답해 문서 키가 있는지 알려 주는 길을 막는다. 상태는 보지 않는다(이미 상신한 문서의 상신 재시도는 서비스가 409로 답한다)."""
    s = S(session)
    doc = s.get(ApDoc, doc_seq)
    if doc is None or doc.drafter_emp_no != emp_of_user(user_seq, session=s):
        raise NotFound("문서를 찾을 수 없습니다.")


def draft_file_put(doc_seq: int, user_seq: int, files: list[dict], *, session: Session | None = None) -> dict:
    """`files = [{file_name, data(bytes), content_type?}]` → `{attach_group_seq, serls, warnings, attachments}`."""
    s = S(session)
    doc = _mine(s, doc_seq, user_seq)
    if not files:
        raise Invalid("올릴 파일이 없습니다.")
    res = attach_put(doc.attach_group_seq, files, doc.sec_grade, doc.data_origin, "03", "ap_doc", doc.doc_seq, session=s)
    gseq, serls = res
    if doc.attach_group_seq != gseq:
        doc.attach_group_seq = gseq
        s.flush()
    return {"attach_group_seq": gseq, "serls": serls, "warnings": list(res.warnings), "attachments": attach_list(gseq, session=s)}


def draft_file_delete(doc_seq: int, user_seq: int, serl: int, *, session: Session | None = None) -> dict:
    """기안자가 더한 파일 하나를 지운다(삭제 표시). ERP 사본(`src_kind` `ERP사본`)은 지울 수 없다."""
    s = S(session)
    doc = _mine(s, doc_seq, user_seq)
    rows = {a["serl"]: a for a in attach_list(doc.attach_group_seq, session=s)}
    row = rows.get(serl)
    if row is None:
        raise NotFound("첨부 파일을 찾을 수 없습니다.")
    if row.get("src_kind_name") == "ERP사본":
        raise Forbidden("ERP에서 가져온 첨부는 지울 수 없습니다.")
    attach_delete(doc.attach_group_seq, serl, "기안자가 지움", session=s)
    return {"attach_group_seq": doc.attach_group_seq, "attachments": attach_list(doc.attach_group_seq, session=s)}
