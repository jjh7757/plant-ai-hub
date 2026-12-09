"""읽는 쪽 시험 공용: 시연 문서 A·B-1·B-2·C·D 만들기(7.13절, `test_demo.py`와 같은 순서·시각), 일반 문서 도우미, 열람 판정 단축 호출."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.services import absence_of  # noqa: F401
from gw.modules.ap import hooks
from gw.modules.ap.erp import ap_on_erp_result
from gw.modules.ap.models import ApDoc
from gw.modules.ap.view import ap_can_view, view_ok
from tests.al.helpers import absence

from .helpers import *  # noqa: F401,F403

T = datetime
D_DAY = T(2027, 1, 18, 9, 0)  # 시연 사례 D(2027-01-18)
YUN_, SEO_ = YUN, SEO


@pytest.fixture(autouse=True)
def real_view_check(_ap_registered):
    """상위 `conftest`가 열람 판정 등록을 비우므로 이 파일들에서는 실제 판정을 건다."""
    hooks.register_view_check(view_ok)


def gwadmin_seq(s) -> int:
    from gw.modules.sy.models import SyUser

    return s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "gwadmin")).one()


def can(s, doc, emp_or_user, at=None):
    return ap_can_view(doc, emp_or_user, at, session=s)


def set_grade(s, doc_id: str, grade: str) -> None:
    doc_of(s, doc_id).sec_grade = code("1508", grade, session=s)
    s.flush()


def general_doc(s, drafter=KIM, *, title="일반 문서", receivers=None, viewers=None, steps=None) -> tuple[int, str]:
    """기안서(일반) 상신까지. 결재선은 추천(기안자가 김도윤이면 정민아 → 배성훈). `(doc_seq, doc_id)`."""
    from gw.modules.al.services import line_suggest

    sug = line_suggest("GEN_DRAFT", drafter, None, None, None, {"sec_grade": "사내"}, None, session=s)
    ln = steps_lines(sug)
    ln["receivers"], ln["viewers"] = receivers or [], viewers or []
    r = gen_draft(s, drafter, title=title, lines=ln)
    did = submit(s, r["doc_seq"], drafter)["doc_id"]
    return r["doc_seq"], did


def build_demo(db, ex) -> dict:
    """7.13절의 문서 A·B-1·B-2·C·D를 처리 함수로 만든다. 돌려주는 값: `{A, B1, B2, C, D: 결재 문서 ID}`, `seq`: doc_seq."""
    ids: dict[str, str] = {}
    seqs: dict[str, int] = {}
    with clock.freeze(T(2026, 3, 9, 10, 0)), db() as s:
        r = erp_draft(ex, s, 1, KIM, "ERP_PJT_BGT", amount="3280000000", title="실행예산_PM팀_202603090001", pjt=PJT, pm=KIM)
        ids["A"] = submit(s, r["doc_seq"], KIM)["doc_id"]
        seqs["A"] = r["doc_seq"]
    with clock.freeze(T(2026, 3, 10, 9, 30)), db() as s:
        act(s, ids["A"], "승인", JUNG, "해당 기안을 승인합니다.")
    with clock.freeze(T(2026, 3, 10, 16, 20)), db() as s:
        act(s, ids["A"], "협조 확인", LIM, "동의. 예산과목별 금액을 확인하였습니다.")
    with clock.freeze(T(2026, 3, 11, 11, 0)), db() as s:
        act(s, ids["A"], "승인", BAE)
    with clock.freeze(T(2026, 3, 12, 14, 0)), db() as s:
        act(s, ids["A"], "승인", KANG, "승인합니다.")
        ap_on_erp_result(seqs["A"], {"reply_serl": 1, "kind": "확정성공", "slip_no": "예산확정", "replied_at": "2026-03-12 14:01"}, session=s)
    # B-1 반려
    with clock.freeze(T(2026, 11, 16, 9, 40)), db() as s:
        r = erp_draft(ex, s, 2, LEE, "ERP_PJT_PUR", amount="168300000", title="구매품의_구매팀_PU1", pjt=PJT, pm=KIM, dept="D500")
        ids["B1"], seqs["B1"] = submit(s, r["doc_seq"], LEE)["doc_id"], r["doc_seq"]
    with clock.freeze(T(2026, 11, 16, 14, 10)), db() as s:
        act(s, ids["B1"], "협조", KIM, "동의")
    with clock.freeze(T(2026, 11, 17, 10, 20)), db() as s:
        act(s, ids["B1"], "반려", NOH, "견적 비교표가 첨부되지 않음")
    # B-2 전결
    with clock.freeze(T(2026, 11, 18, 9, 20)), db() as s:
        r = erp_draft(ex, s, 3, LEE, "ERP_PJT_PUR", amount="168300000", title="구매품의_구매팀_PU1", pjt=PJT, pm=KIM, dept="D500")
        ids["B2"], seqs["B2"] = submit(s, r["doc_seq"], LEE)["doc_id"], r["doc_seq"]
    with clock.freeze(T(2026, 11, 18, 11, 5)), db() as s:
        act(s, ids["B2"], "협조", KIM)
    with clock.freeze(T(2026, 11, 18, 15, 40)), db() as s:
        act(s, ids["B2"], "승인", NOH)
    with clock.freeze(T(2026, 11, 19, 10, 2)), db() as s:
        act(s, ids["B2"], "전결", BAE, "전결합니다.")
        ap_on_erp_result(seqs["B2"], {"reply_serl": 1, "kind": "확정성공", "slip_no": "구매품의확정", "replied_at": "2026-11-19 10:02"}, session=s)
    # D 보류, C 대결
    with clock.freeze(T(2027, 1, 14, 13, 30)), db() as s:
        seqs["D"] = gen_draft(s, KIM, title="2호기 Catch-Up CU-001 실행에 따른 용접 야간 2교대 운영")["doc_seq"]
        ids["D"] = submit(s, seqs["D"], KIM)["doc_id"]
    with clock.freeze(T(2027, 1, 14, 17, 5)), db() as s:
        act(s, ids["D"], "승인", JUNG)
    with clock.freeze(T(2027, 1, 15, 16, 40)), db() as s:
        act(s, ids["D"], "보류", BAE, "야간 안전관리 계획을 붙여 주십시오")
    with clock.freeze(T(2027, 1, 8, 10, 0)), db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="회계전표_일반전표_20270115-0012", grade="사내")
        ids["C"], seqs["C"] = submit(s, r["doc_seq"], HWANG)["doc_id"], r["doc_seq"]
    return {**ids, "seq": seqs}
