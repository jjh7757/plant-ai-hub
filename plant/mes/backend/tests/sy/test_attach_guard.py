"""첨부 API·POP 첨부 쪽 이미지가 묶음이 달린 문서의 공장·등급을 데이터 범위로 대조한다 (01 7.11절, 12절 2026-12-10)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Forbidden

from mes.modules.md.models import MdPlant
from mes.modules.mt.models import MtIssue
from mes.modules.sy import attach_guard as guard
from mes.modules.sy import attach_services as att
from mes.modules.sy.models import SyDataAuth
from mes.modules.sy.seed.s120_groups import add_data_auth

from ..ht.helpers import plan_charge, scene, user_as
from ..md.docs_util import make_doc_with_rev, pdf
from ..mt.util import get_issue, row, send

A = "/api/v1/mes/sy/attach"
POP = "/api/v1/pop"


def _charge_group(db, tag="AG", grade="사내"):
    from mes.modules.ht.models import HtCharge

    with db() as s:
        sc = scene(s, tag)
        ch = plan_charge(s, sc)
        gseq, _ = att.attach_put(None, [("chart.pdf", b"%PDF-1.4 x")], "사내", "자사", "04", "ht_charge", ch.charge_seq,
                                 "POP촬영", session=s)
        c = s.get(HtCharge, ch.charge_seq)
        c.chart_attach_group_seq = gseq
        c.sec_grade = code("1511", grade, session=s)
        return gseq, ch.charge_seq, sc.plant_seq


def _grant(db, worker_seq, plants, *, write=False, grade=None):
    with db() as s:
        for p in plants:
            add_data_auth(s, "공장", worker_seq=worker_seq, plant_seq=p, read=True, write=write)
        if grade:
            add_data_auth(s, "등급", worker_seq=worker_seq, max_grade=grade)


def _other_plant(db) -> int:
    with db() as s:
        return s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P2")).one()


def test_charge_attachment_other_plant_is_closed(db, make_user, login_as):  # 04-14: 문서 공장이 데이터 범위 밖이면 읽기·올리기·삭제 403
    gseq, _, p1 = _charge_group(db, "AG1")
    p2 = _other_plant(db)
    own = user_as(make_user, login_as, "t_ag_own", ["WELDENG"])
    out = user_as(make_user, login_as, "t_ag_out", ["WELDENG"])
    _grant(db, out.worker_seq, [p2], write=True)  # 작업자 행이 그룹 행을 덮는다: P2만
    ro = user_as(make_user, login_as, "t_ag_ro", ["WELDENG"])
    _grant(db, ro.worker_seq, [p1], write=False)
    f = {"file": ("a.pdf", b"%PDF-1.4 y")}
    assert out.get(f"{A}/{gseq}?program_id=04-14").status_code == 403
    assert out.get(f"{A}/{gseq}/1?program_id=04-14").status_code == 403
    assert out.post(f"{A}?program_id=04-14", files=f, data={"group_seq": str(gseq), "sec_grade": "4"}).status_code == 403
    assert out.delete(f"{A}/{gseq}/1?program_id=04-14").status_code == 403
    # 읽기 공장만: 보기는 되고 올리기·삭제는 쓰기 범위가 아니라 403
    assert ro.get(f"{A}/{gseq}?program_id=04-14").status_code == 200
    assert ro.post(f"{A}?program_id=04-14", files=f, data={"group_seq": str(gseq), "sec_grade": "4"}).status_code == 403
    assert ro.delete(f"{A}/{gseq}/1?program_id=04-14").status_code == 403
    # 정상
    assert own.get(f"{A}/{gseq}?program_id=04-14").status_code == 200
    assert own.get(f"{A}/{gseq}/1?program_id=04-14").status_code in (200,)
    up = own.post(f"{A}?program_id=04-14", files=f, data={"group_seq": str(gseq), "sec_grade": "4"})
    assert up.status_code == 200, up.text
    assert own.delete(f"{A}/{gseq}/{up.json()['serl']}?program_id=04-14").status_code == 200


def test_charge_attachment_grade_over_ceiling(db, make_user, login_as):  # 문서 등급이 열람 상한을 넘으면 파일 등급과 무관하게 403
    gseq, _, p1 = _charge_group(db, "AG2", grade="통제기술")
    c = user_as(make_user, login_as, "t_ag_grade", ["WELDENG"])
    _grant(db, c.worker_seq, [p1], write=True, grade="사내")
    assert c.get(f"{A}/{gseq}?program_id=04-14").status_code == 403
    d = user_as(make_user, login_as, "t_ag_grade2", ["WELDENG"])
    _grant(db, d.worker_seq, [p1], write=True, grade="통제기술")
    assert d.get(f"{A}/{gseq}?program_id=04-14").status_code == 200


def test_rev_attachment_grade_over_ceiling(db, make_user, login_as):  # 01-19: 공장 칸이 없는 문서는 등급만 본다
    with db() as s:
        rev = make_doc_with_rev(s, grade="통제기술")
        low = make_doc_with_rev(s, grade="사내")
        g_hi, g_lo = rev.attach_group_seq, low.attach_group_seq
    user_as(make_user, login_as, "t_ag_v", ["VIEWER"])
    v = user_as(make_user, login_as, "t_ag_v2", ["VIEWER"])
    _grant(db, v.worker_seq, [], grade="대외비")
    assert v.get(f"{A}/{g_hi}?program_id=01-19").status_code == 403
    assert v.get(f"{A}/{g_lo}?program_id=01-19").status_code == 200


def test_unresolvable_document_is_closed(db):  # 공장·등급 칸이 없고 등록도 없는 표는 닫는다
    with db() as s:
        with pytest.raises(Forbidden):
            guard.doc_scope(s, "zz_unregistered", {"x": 1})
        assert guard.doc_scope(s, "zz_unregistered", {"plant_seq": 3, "sec_grade": "x"}).plant_seq == 3


# ---------------------------------------------------------------- POP

def _issue_group(erp_call, db, out_no, *, plant_seq=None, grade="사내"):
    send(erp_call, db, out_no, [row(1, 1)])
    iss = get_issue(db, out_no).issue_seq
    with db() as s:
        g, serls = att.attach_put(None, [("a.pdf", pdf(pages=2))], "사내", "자사", "03", "mt_issue", iss, session=s)
        i = s.get(MtIssue, iss)
        i.attach_group_seq = g
        i.sec_grade = code("1511", grade, session=s)
        if plant_seq:
            i.plant_seq = plant_seq
    return g, serls[0]


def test_pop_attach_page_follows_document_scope(erp_call, db, pop_login):  # S3: 단말 공장 = 문서 공장, 작업자 열람 상한
    c = pop_login("190027", crew="WC150-A")
    g, sl = _issue_group(erp_call, db, "TO2026AG01")
    r = c.get(f"{POP}/attach/{g}/{sl}/pages/1")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    g2, sl2 = _issue_group(erp_call, db, "TO2026AG02", plant_seq=_other_plant(db))
    assert c.get(f"{POP}/attach/{g2}/{sl2}/pages/1").status_code == 403  # 다른 공장 문서
    g3, sl3 = _issue_group(erp_call, db, "TO2026AG03", grade="통제기술")
    assert c.get(f"{POP}/attach/{g3}/{sl3}/pages/1").status_code == 403  # 문서 등급 초과
    assert c.get(f"{POP}/attach/999999/1/pages/1").status_code == 404


def test_pop_attach_page_closed_for_other_tables(db, pop_login):  # POP이 내주지 않는 표(ITP 서명본·WPQ 성적 등)의 묶음은 POP에서 닫힌다
    c = pop_login("190027", crew="WC150-A")
    with db() as s:
        g, serls = att.attach_put(None, [("a.pdf", pdf())], "사내", "자사", "05", "qi_itp", None, session=s)
    assert c.get(f"{POP}/attach/{g}/{serls[0]}/pages/1").status_code == 403


def test_locked_and_need_func_and_delete_guard(db, make_user, login_as, monkeypatch):  # DocScope.locked·need_func·파일 단위 삭제 가드(2026-12-10 추가)
    gseq, _, p1 = _charge_group(db, "AG9")
    own = user_as(make_user, login_as, "t_ag_lock", ["WELDENG"])
    f = {"file": ("a.pdf", b"%PDF-1.4 y")}
    up = own.post(f"{A}?program_id=04-14", files=f, data={"group_seq": str(gseq), "sec_grade": "4"})
    assert up.status_code == 200, up.text
    serl = up.json()["serl"]
    scope = {"locked": None, "need_func": None}

    def resolver(s, doc):
        return guard.DocScope(plant_seq=p1, locked=scope["locked"], need_func=scope["need_func"])

    monkeypatch.setitem(guard._GUARDS, "ht_charge", (resolver, False))
    scope["locked"] = "닫힌 문서입니다."  # 닫힘: 읽기는 되고 올리기·삭제는 409 + 문구
    assert own.get(f"{A}/{gseq}?program_id=04-14").status_code == 200
    r = own.post(f"{A}?program_id=04-14", files=f, data={"group_seq": str(gseq), "sec_grade": "4"})
    assert r.status_code == 409 and "닫힌 문서" in r.text
    r = own.delete(f"{A}/{gseq}/{serl}?program_id=04-14")
    assert r.status_code == 409 and "닫힌 문서" in r.text
    scope["locked"], scope["need_func"] = None, "NO.SUCH.FUNC"  # 기능 권한 없음: 읽기는 되고 쓰기는 403
    assert own.get(f"{A}/{gseq}?program_id=04-14").status_code == 200
    assert own.post(f"{A}?program_id=04-14", files=f, data={"group_seq": str(gseq), "sec_grade": "4"}).status_code == 403
    assert own.delete(f"{A}/{gseq}/{serl}?program_id=04-14").status_code == 403
    scope["need_func"] = None
    seen = []
    monkeypatch.setattr(guard, "_DELETE_GUARDS", [lambda s, g, n: seen.append((g, n)) or "이 파일은 지울 수 없습니다."])  # 파일 단위 삭제 가드
    r = own.delete(f"{A}/{gseq}/{serl}?program_id=04-14")
    assert r.status_code == 409 and "지울 수 없" in r.text and seen == [(gseq, serl)]
    monkeypatch.setattr(guard, "_DELETE_GUARDS", [])
    assert own.delete(f"{A}/{gseq}/{serl}?program_id=04-14").status_code == 200
