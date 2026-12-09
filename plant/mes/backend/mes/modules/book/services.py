"""06 데이터북(`book`, 테이블 접두어 `db_`)이 다른 문서에 주는 처리 — MES 06 9.3절 "다른 문서에 주는 처리" 중 `book`이 소유하는 것
(`book_check`·`book_of_unit`). 이 표가 원본이고 개요 7.1절의 06 행은 옮긴 것이다. 추적 처리는 `mes.modules.tr.services`에 있다.

05 부적합 재개 경고(05 7.14절)·06-01·06-14가 `book_of_unit`을 부른다. 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `book_seq | book_no`처럼 `int | str`이면 `int`는 키, `str`은 데이터북번호로 찾는다.
- 결과는 **dict**다. 키 이름은 설계서 7.11·7.15절이 적은 그대로이고, 이 파일이 더한 것은 "(정함)"이라고 적었다. 키를 더하는 것만 한다.
- 코드 칸은 7자리 코드값을 그대로 담고, 사람이 읽을 이름은 `…_name` 키를 더한다(`status` + `status_name`).
- 거절은 `BookReject(code, message)` 예외로 낸다(정함). `book_of_unit`은 읽기만 하고 거절하지 않는다(없으면 `None`).

## 상태

| 처리 | 상태 |
|---|---|
| `book_of_unit` | 구현함(읽기만) |
| `book_check` | 서명만(`NotImplementedError`). 뒤 에이전트가 구현하며 이 파일의 테스트를 바꾼다 |

## 06이 부르는 다른 문서의 처리(`book_check` 구현 때 이 모듈에서 부른다, 7.11절)

05 `open_ncr`·`trv_get`·`insp_book_items`, 02 `wo_siblings`, 04 `joint_list`·`joint_get`·`weld_book_items`, 03 `mt_tag_get`, 01 `mes.core`(`attach_list`,
`doc_list`, `next_no`, `env`, `code`).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.db import current_session

from ..sy import services as _sy
from .models import DbBook, DbCheckRun, DbIssue

__all__ = ["BookReject", "CHECK_KINDS", "book_check", "book_of_unit"]

CHECK_KINDS = ("수동", "자동", "발행전")  # 코드 6516


class BookReject(Exception):
    """데이터북 처리의 거절. `code` = 거절 코드, `message` = 사람이 읽을 문장. (정함)

    `book_check`의 코드: `not_found`(데이터북이 없음), `bad_kind`(`kind`가 수동·자동·발행전이 아님), `void_book`(상태가 `무효`).
    """

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 조회 (구현함)


def book_of_unit(unit_no: str, plant_seq: int | None = None, *, session: Session | None = None) -> dict | None:
    """호기의 데이터북 요약(9.3절 `book_of_unit(unit_no, plant_seq=None)`, 7.15절). 읽기만 한다. 데이터북이 없으면 `None`.

    호기 하나에 데이터북 하나다(`무효` 제외, 7.8절). **`무효` 데이터북은 없는 것으로 본다** — 그 호기에 `무효`뿐이면 `None`(정함).
    `plant_seq`를 주면 그 공장의 호기만, 안 주면 모든 공장에서 찾는다. 호기번호가 비었으면 `None`.

    출력: `{book_seq, book_no, status, cur_rev, issued_at, block_cnt, last_check_at, changed_after_issue}` + 더한 키(정함) `status_name`,
    `plant_seq`, `unit_no`, `warn_cnt`, `deliv_plan_date`.
    - `status`: 6510 코드값(`조립중`·`발행`·`개정중`). `cur_rev`: 마지막 발행 Rev, 발행 전이면 `None`.
    - `issued_at`: 마지막 발행일시(`db_issue`의 가장 큰 `issued_at`), 발행 이력이 없으면 `None`.
    - `block_cnt`: 마지막 점검의 막음 건수, `last_check_at`: 마지막 점검 일시(`db_check_run.run_at`), 점검한 적 없으면 `None`.
    - `changed_after_issue`: 발행 뒤 원본 변경 표시(bool, 7.13절).

    부르는 문서: 05 부적합 재개 경고(05 7.14절), 06-01, 06-14. 2차 후보 IF-MES-10의 원천(7.15절).
    """
    s = _s(session)
    if unit_no is None or not str(unit_no).strip():
        return None
    q = select(DbBook).where(DbBook.unit_no == str(unit_no).strip(), DbBook.status != code("6510", "무효", session=s))
    if plant_seq is not None:
        q = q.where(DbBook.plant_seq == plant_seq)
    b = s.scalars(q.order_by(DbBook.book_seq)).first()
    if b is None:
        return None
    issued_at = s.scalar(select(func.max(DbIssue.issued_at)).where(DbIssue.book_seq == b.book_seq))
    last_check = s.get(DbCheckRun, b.last_check_seq) if b.last_check_seq else None
    return {
        "book_seq": b.book_seq, "book_no": b.book_no, "status": b.status, "status_name": _sy.code_name(b.status, session=s),
        "cur_rev": b.cur_rev, "issued_at": issued_at, "block_cnt": b.block_cnt,
        "last_check_at": last_check.run_at if last_check else None, "changed_after_issue": bool(b.changed_after_issue),
        "plant_seq": b.plant_seq, "unit_no": b.unit_no, "warn_cnt": b.warn_cnt, "deliv_plan_date": b.deliv_plan_date,
    }


# ================================================================ 서명만 (뒤 에이전트가 구현)


def book_check(book: int | str, kind: str, *, session: Session | None = None) -> dict:
    """데이터북 점검(9.3절 `book_check(book, kind)`, 7.11절). 점검 결과를 **저장한다**(`db_check_run`·`db_check_item`, 마지막 점검 칸).

    입력: `book` = `book_seq`(int) 또는 `book_no`(str). `kind` = `수동`·`자동`·`발행전`(코드 6516, `CHECK_KINDS`).

    출력(7.11절): `{check_seq, result, block_cnt, warn_cnt, items}`
    - `result`: 6515 코드값(막음이 있으면 `막음`, 없고 경고가 있으면 `경고`, 아니면 `통과` — 정함).
    - `items`: `[{check_cd, result, target_text, target_cnt, detail, src_call, link_program}]`. 점검항목(6514)마다 한 줄. `check_cd`·`result`는 7자리 코드값
      (이름은 `check_name`·`result_name`으로 더한다 — 정함). `link_program`은 바로가기 화면 ID.

    점검은 **원본 처리**로 한다. 계보 색인을 쓰지 않는다(4.2절, 7.11절). 점검은 읽기만 한다 — 원본을 고치지 않는다.
    다른 문서가 부르면 점검 기록을 남기므로, 다른 문서에는 결과 조회인 `book_of_unit`을 권한다(9.3절 아래 글).

    오류: `BookReject` — `not_found`, `bad_kind`, `void_book`.
    부르는 문서: 06-08, `RP.DAILY`(`자동`), 발행(`발행전`, 7.12절 3). 근거: 06 7.11절, 9.3절.
    """
    _s(session)
    raise NotImplementedError("06 book_check: 아직 구현 전")
