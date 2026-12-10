"""데이터북 처리가 함께 쓰는 도우미(조회·이력·상태 검사·작성자). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

- 거절은 `plant_common.errors`의 `Invalid`(422)·`Conflict`(409)·`Forbidden`(403)·`NotFound`(404)로 낸다(06-07 `tmpl_services`와 같다).
  점검만 `BookReject`(`services.py`)를 쓴다(9.3절 `book_check`의 오류).
- 상태 이름은 6510: 조립중·발행·개정중·무효. 열린 상태 = 조립중·개정중(수록·점검·발행을 할 수 있다, 4.3절).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.errors import Conflict, Forbidden, NotFound

from ..sy.services import Who, can_view_doc, code, code_name, data_scope, grade_ceiling, grade_level, has_func, system_user
from .models import DbBook, DbBookHist, DbBookItem, DbBookSec

OPEN_STATES = ("조립중", "개정중")
ASSEMBLE_FUNC, CHECK_FUNC, ISSUE_FUNC, SUBMIT_FUNC = "DB.ASSEMBLE", "DB.CHECK", "DB.ISSUE", "DB.SUBMIT"


def get_book(s: Session, book: int | str | DbBook, *, plant_seq: int | None = None) -> DbBook:
    """`int` = `book_seq`, `str` = `book_no`. 없으면 404. `plant_seq`를 주면 다른 공장 것은 없는 것처럼 404가 아니라 403이다(호출한 화면이 거른다)."""
    if isinstance(book, DbBook):
        b = book
    elif isinstance(book, int) and not isinstance(book, bool):
        b = s.get(DbBook, book)
    else:
        b = s.scalars(select(DbBook).where(DbBook.book_no == str(book).strip())).first()
    if b is None:
        raise NotFound("데이터북이 없습니다. 다시 조회하십시오.")
    return b


def state(s: Session, b: DbBook) -> str:
    return code_name(b.status, session=s) or ""


def need_open(s: Session, b: DbBook, what: str = "바꿀") -> None:
    """조립중·개정중만(4.3절 "발행 상태에서는 수록 항목을 바꾸지 못한다")."""
    st = state(s, b)
    if st not in OPEN_STATES:
        raise Conflict(f"상태가 '{st}'인 데이터북은 {what} 수 없습니다. 조립중·개정중일 때만 됩니다.")


def uid(s: Session, by: int | None = None) -> int:
    """작성자 키(사용자). 안 주면 지금 맥락의 사용자, 그것도 없으면 SYSTEM."""
    if by is not None:
        return int(by)
    cur = ctxmod.current().user_seq
    return int(cur) if cur is not None else system_user("SYSTEM", session=s)


def user_seq_of(who: Who) -> int | None:
    if who is None or isinstance(who, int):
        return None
    return getattr(who, "user_seq", None)


def need_func(who: Who, func_cd: str, s: Session, what: str) -> None:
    """`who`를 주면 기능 권한을 서버가 본다(화면은 늘 준다). 안 주면 시스템 처리(배치)다."""
    if who is not None and not has_func(who, func_cd, session=s):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


def hist(s: Session, b: DbBook, event: str, detail: str, *, rev_no: int | None = None, sec_no: str | None = None, by: int | None = None) -> DbBookHist:
    """`db_book_hist`(6.6절, 코드 6520)."""
    h = DbBookHist(book_seq=b.book_seq, event=code("6520", event, session=s), rev_no=rev_no, sec_no=sec_no, detail=detail[:500],
                   by_user=uid(s, by), at=clock.now())
    s.add(h)
    s.flush()
    return h


def secs_of(s: Session, book_seq: int) -> list[DbBookSec]:
    return list(s.scalars(select(DbBookSec).where(DbBookSec.book_seq == book_seq).order_by(DbBookSec.sec_no)))


def sec_of(s: Session, book_seq: int, sec_no: str) -> DbBookSec | None:
    return s.get(DbBookSec, (book_seq, sec_no))


def used_items(s: Session, book_seq: int, sec_no: str | None = None) -> list[DbBookItem]:
    """`사용` 수록 항목(목차 순번, 항목 순번 순)."""
    q = select(DbBookItem).where(DbBookItem.book_seq == book_seq, DbBookItem.item_status == code("6521", "사용", session=s))
    if sec_no is not None:
        q = q.where(DbBookItem.sec_no == sec_no)
    return list(s.scalars(q.order_by(DbBookItem.sec_no, DbBookItem.line_no, DbBookItem.bitem_seq)))


def item_of_book(s: Session, book_seq: int, bitem_seq: int) -> DbBookItem:
    """수록 항목 키로 행을 찾을 때 **그 데이터북의 것인지** 대조한다(다른 데이터북의 행이면 404 — 있는지 없는지 알려 주지 않는다)."""
    it = s.get(DbBookItem, int(bitem_seq)) if bitem_seq not in (None, "") else None
    if it is None or it.book_seq != book_seq:
        raise NotFound("수록 항목이 없습니다. 다시 조회하십시오.")
    return it


# ---------------------------------------------------------------- 공장·등급 (8.3절 · 7.16절) — 화면·출력·파일 주소가 같은 판정을 쓴다


def can_read_plant(who: Who, plant_seq: int | None, s: Session) -> bool:
    return plant_seq in data_scope(who, "공장", session=s)["read"]


def can_write_plant(who: Who, plant_seq: int | None, s: Session) -> bool:
    return plant_seq in data_scope(who, "공장", session=s)["write"]


def grade_over(who: Who, grade: str | None, s: Session) -> bool:
    """등급이 사용자의 열람 상한을 넘는가(7.16절 "출력의 등급은 출력에 든 것 중 가장 높은 등급")."""
    return grade_level(grade, session=s) > grade_level(grade_ceiling(who, session=s), session=s)


def heat_verdict(t: dict | None) -> str:
    """식별표의 용해번호 대조 판정(7.11절): `일치` · `불일치(해제)` · `불일치` · `대조 전`.

    03은 재대조 뒤에도 해제 기록(`released_at`)을 지우지 않는다(03 7.14절: 해제 기록과 "다시 대조한 결과"가 함께 남는다).
    그래서 해제 시각이 마지막 대조 시각(`verify.verified_at`) 이후일 때만 "그 불일치에 대한 해제"로 본다. 재대조가 또 불일치이면 막는다.
    """
    t = t or {}
    v = t.get("verify") or {}
    res = v.get("result_name")
    if res == "불일치":
        rel, ver = t.get("released_at"), v.get("verified_at")
        return "불일치(해제)" if rel is not None and (ver is None or rel >= ver) else "불일치"
    return res or "대조 전"


def print_allowed(who: Who, grade: str | None, s: Session) -> bool:
    """목차 출력(인쇄·PDF)을 해도 되는가: 01 `can_view_doc(…, '관리화면')`의 `print`를 따른다(5.10절 규칙 ④, 7.16절 출력 행).
    열람 상한 초과(`거부`)이거나 `print`가 꺼져 있으면(등급 ≥ `att.block_download_grade`, 곧 대외비 이상은 누구에게나 보기 전용) 거짓이다.
    01 7.2절 표에는 등급별 출력 권한이 따로 없다 — 화면의 출력 권한(`can_print`)은 `print`가 참일 때 더해지는 조건이다. 목차를 "보기"만 하려면 발행본의
    목차 PDF(`toc_attach_group_seq`)를 01 첨부의 화면 보기로 연다(12절). 수록 파일의 보기·내려받기·반출은 01 `attach_get`·`attach_export`가 따로 판정한다."""
    v = can_view_doc(who, grade, "관리화면", session=s)
    return v.result != "거부" and bool(v.print)


def years_after(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 2월 29일
        return d.replace(year=d.year + years, day=28)


def now() -> datetime:
    return clock.now()
