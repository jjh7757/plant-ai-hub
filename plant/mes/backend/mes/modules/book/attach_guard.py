"""06 첨부 묶음의 문서 범위 (sy `attach_guard`, 01 7.11절). 데이터북 표에는 공장 칸이 없어(`book_seq`만 있다) 데이터북의 공장·등급·상태로 푼다.

- `db_book_item`: [항목 추가]로 올리는 파일(첨부 화면 틀, 06-08 `attach_source`) — 문서 = 수록 항목 행. 아직 어느 수록 항목에도 달리지 않은 새 묶음은 문서가 없어 통과하고
  (만든 사람만 쓴다, `attach_api`), 달린 뒤에는 그 데이터북의 공장·등급으로 판정한다. 기능은 `DB.ASSEMBLE`.
  **닫힘(2026-12-10)**: 상태가 `발행`·`무효`면 올리기·삭제가 409다(4.3절 "발행 상태에서는 수록 항목을 바꾸지 못한다", 7.12절 잠금). `개정중`은 열린다(4.3절).
- `db_issue`: 발행 때 만든 목차 PDF 묶음(`toc_attach_group_seq`). 발행본이라 늘 닫힘.
- `db_submit`: 수령 확인 묶음(`receipt_attach_group_seq`). 기능 `DB.SUBMIT`(제출 기록을 남길 권한). 무효 데이터북만 닫힘.
- **발행본이 가리키는 파일**(`db_issue_file`의 묶음·순번)은 어느 화면의 묶음이든 삭제 표시를 못 한다(12절). `개정중`에 같은 묶음에 새 파일을 더하는 것은 된다
  (발행본 목록은 바뀌지 않는다). 개정이 새 묶음(도면 개정 변경, 다시 만든 일람표 등)을 쓰면 옛 묶음은 발행본으로 남는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from ..sy.attach_guard import DocScope, register_attach_guard, register_delete_guard
from ..sy.services import code_name
from .common import ASSEMBLE_FUNC, ISSUE_FUNC, SUBMIT_FUNC
from .models import DbBook, DbIssueFile


def _book_of(s, doc):
    return s.get(DbBook, doc["book_seq"]) if doc.get("book_seq") else None


def _item_scope(s, doc) -> DocScope | None:
    b = _book_of(s, doc)
    if b is None:
        return None
    st = code_name(b.status, session=s)
    locked = f"상태가 '{st}'인 데이터북의 수록 첨부는 바꿀 수 없습니다. 발행본은 개정을 시작한 뒤에 고칩니다." if st in ("발행", "무효") else None
    return DocScope(plant_seq=b.plant_seq, sec_grade=doc.get("sec_grade") or b.sec_grade, locked=locked, need_func=ASSEMBLE_FUNC)


def _issue_scope(s, doc) -> DocScope | None:
    b = _book_of(s, doc)
    if b is None:
        return None
    return DocScope(plant_seq=b.plant_seq, sec_grade=doc.get("sec_grade") or b.sec_grade, locked="발행본 목차 PDF는 바꿀 수 없습니다.", need_func=ISSUE_FUNC)


def _submit_scope(s, doc) -> DocScope | None:
    b = _book_of(s, doc)
    if b is None:
        return None
    locked = "무효 데이터북의 제출 기록 첨부는 바꿀 수 없습니다." if code_name(b.status, session=s) == "무효" else None
    return DocScope(plant_seq=b.plant_seq, sec_grade=b.sec_grade, locked=locked, need_func=SUBMIT_FUNC)


def _issued_file_lock(s, group_seq: int, serl: int) -> str | None:
    """이 파일을 가리키는 발행본이 있으면 삭제 표시를 못 한다(7.12절 발행본 보존)."""
    n = s.scalar(select(func.count()).select_from(DbIssueFile).where(DbIssueFile.attach_group_seq == group_seq, DbIssueFile.serl == serl))
    return "데이터북 발행본이 가리키는 파일이라 삭제 표시를 할 수 없습니다. 발행본은 보존 기한까지 그대로 남깁니다." if n else None


register_attach_guard("db_book_item", _item_scope)
register_attach_guard("db_issue", _issue_scope)
register_attach_guard("db_submit", _submit_scope)
register_delete_guard(_issued_file_lock)
