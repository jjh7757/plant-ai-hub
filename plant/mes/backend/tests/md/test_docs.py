"""표준류·도면의 개정과 열람 (MES 01 7.10절): 개정 전이, 유효 하나, 네 눈, 등급 하한, 문서 찾기, 그날 유효 개정, 뷰어 처리."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes import core
from mes.modules.md import doc_services as ds
from mes.modules.md.models import MdDrawingItem, MdStdDoc, MdStdDocRev
from mes.modules.sy import attach_services as att
from mes.modules.sy.models import SyDocViewLog

from tests.md.docs_util import as_user, make_std_doc, mk_item, mk_proc, mk_routing, mk_wc, pdf, principal

WI, IS, DWG = ds.KIND_WI, ds.KIND_IS, ds.KIND_DWG


def _status(rev) -> str:
    return core.code_name(rev.status)


def _live(s, doc, rev):
    """승인 절차 없이 유효로(찾기·뷰어 규칙 시험용)."""
    rev.status = core.code("1510", "유효")
    doc.current_rev_seq = rev.doc_rev_seq
    s.flush()


def _add_body(s, rev, table="md_std_doc_rev", grade="사내"):
    seq = getattr(rev, "doc_rev_seq", None) or rev.dwg_rev_seq
    att.attach_put(rev.attach_group_seq, [("b.pdf", pdf())], grade, "자사", "01", table, seq, session=s)


# ---------------------------------------------------------------- 채번·개정번호


def test_doc_no_numbering_and_rev_no(db, make_user):  # 01 3.3·7.7 문서번호 WI-(공정코드)-일련, Rev는 0부터 하나씩
    u = make_user("dc_author1", groups=["PRODCTL"])
    with db() as s:
        d1, r1 = make_std_doc(s, WI, author=u, proc_cd="TD51")
        d2, _ = make_std_doc(s, WI, author=u, proc_cd="TD51")
        d3, _ = make_std_doc(s, IS, author=u, proc_cd="TD51")
        assert d1.doc_no == "WI-TD51-001" and d2.doc_no == "WI-TD51-002" and d3.doc_no == "IS-TD51-001"
        assert r1.rev_no == "0" and _status(r1) == "작성" and r1.drafted_by == u.user_seq
        assert core.code_name(d1.doc_kind) == WI and d1.use_yn and d1.current_rev_seq is None


def test_new_rev_blocked_while_in_progress(db, make_user):  # 01 7.10 진행 중 개정이 있으면 새 개정 없음
    u = make_user("dc_author2", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=u)
        with pytest.raises(Conflict, match="진행 중"):
            ds.rev_create(WI, doc.doc_seq, session=s)


# ---------------------------------------------------------------- 전이와 시행


def test_flow_submit_approve_makes_effective_and_obsoletes_previous(db, make_user):  # 01 7.10 유효 개정 하나
    author = make_user("dc_author3", groups=["PRODCTL"])
    boss = make_user("dc_boss3", groups=["WELDENG"])  # MD.DOC.APPROVE.WI
    with db() as s:
        doc, rev0 = make_std_doc(s, WI, author=author)
        ds.rev_submit(WI, rev0.doc_rev_seq, session=s)
        assert _status(rev0) == "검토"
        ds.rev_approve(WI, rev0.doc_rev_seq, principal(boss), session=s)
        assert _status(rev0) == "유효" and doc.current_rev_seq == rev0.doc_rev_seq
        assert rev0.approved_by == boss.user_seq and rev0.approved_at and rev0.reviewed_by == boss.user_seq
        # 새 개정이 유효가 되면 같은 트랜잭션에서 앞 유효 개정이 폐지되고 current_rev_seq가 옮겨 간다
        with as_user(author):
            rev1 = ds.rev_create(WI, doc.doc_seq, change_summary="예열 온도 변경", session=s)
        _add_body(s, rev1)
        assert rev1.rev_no == "1"
        ds.rev_submit(WI, rev1.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev1.doc_rev_seq, principal(boss), session=s)
        assert _status(rev1) == "유효" and doc.current_rev_seq == rev1.doc_rev_seq
        assert _status(rev0) == "폐지" and rev0.obsoleted_at is not None
        live = s.scalars(select(MdStdDocRev).where(MdStdDocRev.doc_seq == doc.doc_seq,
                                                    MdStdDocRev.status == core.code("1510", "유효"))).all()
        assert len(live) == 1


def test_submit_needs_summary_and_file(db, make_user):  # 01 5.19 검토 요청: 바뀐 점·본문 파일이 있어야
    u = make_user("dc_author4", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=u, with_file=False)
        with pytest.raises(Invalid, match="본문 파일"):
            ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        _add_body(s, rev)
        rev.change_summary = "  "
        with pytest.raises(Invalid, match="바꾼 점"):
            ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        rev.change_summary = "내용"
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        with pytest.raises(Conflict, match="작성"):  # 검토 상태에서 다시 요청 불가
            ds.rev_submit(WI, rev.doc_rev_seq, session=s)


def test_approve_four_eyes_and_function(db, make_user):  # 01 7.10 네 눈: 작성자≠승인자, 기능권한 필요
    author = make_user("dc_author5", groups=["PRODCTL"])  # 기능은 있으나 작성자 본인
    nofunc = make_user("dc_nofunc5", groups=["QAMGR"])  # 검사기준서만 승인, 작업표준서 기능 없음
    other = make_user("dc_other5", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=author)
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        with pytest.raises(Forbidden, match="작성자와 승인자"):
            ds.rev_approve(WI, rev.doc_rev_seq, principal(author), session=s)
        with pytest.raises(Forbidden, match="MD.DOC.APPROVE.WI"):
            ds.rev_approve(WI, rev.doc_rev_seq, principal(nofunc), session=s)
        d2, r2 = make_std_doc(s, WI, author=author, proc_cd="TD52")  # 작성 상태에서는 승인할 수 없다
        with pytest.raises(Conflict, match="검토"):
            ds.rev_approve(WI, r2.doc_rev_seq, principal(other), session=s)
        ds.rev_approve(WI, rev.doc_rev_seq, principal(other), session=s)
        assert _status(rev) == "유효"


def test_inspection_standard_approve_function_is_qamgr(db, make_user):  # 01 8.2 검사기준서 승인 = MD.DOC.APPROVE.IS(QAMGR)
    author = make_user("dc_author6", groups=["PRODCTL"])
    qa = make_user("dc_qa6", groups=["QAMGR"])
    weld = make_user("dc_prod6", groups=["WELDENG"])
    with db() as s:
        doc, rev = make_std_doc(s, IS, author=author, proc_cd="TD70")
        ds.rev_submit(IS, rev.doc_rev_seq, session=s)
        with pytest.raises(Forbidden, match="MD.DOC.APPROVE.IS"):
            ds.rev_approve(IS, rev.doc_rev_seq, principal(weld), session=s)
        ds.rev_approve(IS, rev.doc_rev_seq, principal(qa), session=s)
        assert doc.current_rev_seq == rev.doc_rev_seq


def test_reject_returns_to_draft(db, make_user):  # 01 5.19 [반려]: 검토 → 작성
    author = make_user("dc_author7", groups=["PRODCTL"])
    boss = make_user("dc_boss7", groups=["WELDENG"])
    nobody = make_user("dc_none7")
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=author)
        with pytest.raises(Conflict):
            ds.rev_reject(WI, rev.doc_rev_seq, principal(boss), session=s)  # 작성 상태는 반려할 게 없다
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        with pytest.raises(Forbidden):
            ds.rev_reject(WI, rev.doc_rev_seq, principal(nobody), session=s)
        ds.rev_reject(WI, rev.doc_rev_seq, principal(boss), session=s)
        assert _status(rev) == "작성"


def test_future_effective_date_stays_approved_until_job(db, make_user):  # 01 7.10 시행: 미래면 승인, MD.DOC.EFFECTIVE가 시행일에 유효로
    author = make_user("dc_author8", groups=["PRODCTL"])
    boss = make_user("dc_boss8", groups=["WELDENG"])
    today = date(2027, 1, 18)
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=author)
        rev.effective_from = today + timedelta(days=3)
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev.doc_rev_seq, principal(boss), today=today, session=s)
        assert _status(rev) == "승인" and doc.current_rev_seq is None
        assert ds.doc_effective_due(today + timedelta(days=2), session=s) == []
        assert ds.doc_effective_due(today + timedelta(days=3), session=s) == [(WI, rev.doc_rev_seq)]
        assert _status(rev) == "유효" and doc.current_rev_seq == rev.doc_rev_seq
        assert ds.doc_effective_due(today + timedelta(days=4), session=s) == []  # 두 번 돌려도 그대로


def test_effective_due_replaces_previous(db, make_user):  # 01 7.10: 시행일에 유효가 되면 앞 유효 개정은 같은 때 폐지
    author = make_user("dc_author9", groups=["PRODCTL"])
    boss = make_user("dc_boss9", groups=["WELDENG"])
    today = date(2027, 1, 18)
    with db() as s:
        doc, rev0 = make_std_doc(s, WI, author=author)
        ds.rev_submit(WI, rev0.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev0.doc_rev_seq, principal(boss), session=s)
        with as_user(author):
            rev1 = ds.rev_create(WI, doc.doc_seq, change_summary="다음 판", effective_from=today + timedelta(days=5),
                                 session=s)
        _add_body(s, rev1)
        ds.rev_submit(WI, rev1.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev1.doc_rev_seq, principal(boss), today=today, session=s)
        assert _status(rev0) == "유효" and doc.current_rev_seq == rev0.doc_rev_seq  # 시행 전까지 옛 개정이 유효
        ds.doc_effective_due(today + timedelta(days=5), session=s)
        assert _status(rev0) == "폐지" and _status(rev1) == "유효" and doc.current_rev_seq == rev1.doc_rev_seq


def test_on_rev_effective_hook(db, make_user):  # 01 7.10 새 개정 알림 자리: 유효가 되는 같은 트랜잭션에서 훅이 불린다
    author = make_user("dc_author10", groups=["PRODCTL"])
    boss = make_user("dc_boss10", groups=["WELDENG"])
    seen = []
    ds.ON_REV_EFFECTIVE.append(lambda s, kind, doc, rev: seen.append((kind, doc.doc_no, rev.rev_no)))
    hook = ds.ON_REV_EFFECTIVE[-1]
    try:
        with db() as s:
            doc, rev = make_std_doc(s, WI, author=author)
            ds.rev_submit(WI, rev.doc_rev_seq, session=s)
            ds.rev_approve(WI, rev.doc_rev_seq, principal(boss), session=s)
            assert seen == [(WI, doc.doc_no, "0")]
    finally:
        ds.ON_REV_EFFECTIVE.remove(hook)


# ---------------------------------------------------------------- 7.10 새 개정 알림 SY-DOC-REV


def _doc_rev_items(s):
    from mes.modules.nt.models import NtItem, NtRule

    seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "SY-DOC-REV")).one()
    return list(s.scalars(select(NtItem).where(NtItem.rule_seq == seq).order_by(NtItem.item_seq)))


def _crew_and_wc(s):
    from mes.modules.md.models import MdCrew

    c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    return c.crew_seq, c.wc_seq


def test_new_rev_notifies_scope_crews_immediate(db, make_user):  # 7.10·7.12: 유효가 되면 적용 범위 워크센터의 작업반 POP 띠에 알림
    author = make_user("dc_author20", groups=["PRODCTL"])
    boss = make_user("dc_boss20", groups=["WELDENG"])
    with db() as s:
        crew, wc = _crew_and_wc(s)
        doc, rev = make_std_doc(s, WI, author=author, scope=({"wc_seq": wc},))
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        assert _doc_rev_items(s) == []  # 유효가 되기 전에는 없다
        ds.rev_approve(WI, rev.doc_rev_seq, principal(boss), session=s)
        got = _doc_rev_items(s)
        assert len(got) == 1 and got[0].recipient_crew_seq == crew
        assert doc.doc_no in got[0].message and "Rev 0" in got[0].message


def test_new_rev_notifies_when_effective_by_job(db, make_user):  # 7.10: 시행일에 MD.DOC.EFFECTIVE가 유효로 바꿀 때도 알림
    author = make_user("dc_author21", groups=["PRODCTL"])
    boss = make_user("dc_boss21", groups=["WELDENG"])
    today = date(2027, 1, 18)
    with db() as s:
        crew, wc = _crew_and_wc(s)
        doc, rev = make_std_doc(s, WI, author=author, scope=({"wc_seq": wc},))
        rev.effective_from = today + timedelta(days=3)
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev.doc_rev_seq, principal(boss), today=today, session=s)
        assert _doc_rev_items(s) == []  # 승인만 된 때는 없다
        ds.doc_effective_due(today + timedelta(days=3), session=s)
        assert [i.recipient_crew_seq for i in _doc_rev_items(s)] == [crew]


def test_new_rev_without_wc_uses_process_workcenters(db, make_user):  # 7.10: 범위에 워크센터가 없으면 그 공정의 워크센터 작업반 모두
    from mes.modules.md.models import MdItemProcWc, MdRoutingStep
    from tests.md.docs_util import SEED

    author = make_user("dc_author22", groups=["PRODCTL"])
    boss = make_user("dc_boss22", groups=["WELDENG"])
    with db() as s:
        crew, wc = _crew_and_wc(s)
        proc = mk_proc(s, "TD58")
        routing = mk_routing(s, "TDR58")
        item = mk_item(s, "TDI-580")
        s.add(MdRoutingStep(routing_seq=routing, step_no=10, proc_seq=proc, is_last=False, **SEED))
        s.add(MdItemProcWc(item_seq=item, routing_seq=routing, step_no=10, wc_seq=wc, is_default=True,
                           proc_item_name="시험", proc_item_no="TD58-1", std_time_min=1, **SEED))
        s.flush()
        doc, rev = make_std_doc(s, WI, author=author, proc_cd="TD58", scope=({},))
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev.doc_rev_seq, principal(boss), session=s)
        assert crew in [i.recipient_crew_seq for i in _doc_rev_items(s)]


# ---------------------------------------------------------------- 등급·출처


def test_grade_floor_from_scope_items(db, make_user):  # 01 7.10 등급 하한: 적용 범위 품목 등급 중 가장 높은 것(없으면 사내)
    u = make_user("dc_author11", groups=["PRODCTL"])
    with db() as s:
        with pytest.raises(Invalid, match=r"사내\) 이상"):  # 품목이 없으면 하한은 사내
            make_std_doc(s, WI, author=u, grade="공개")
        it = mk_item(s, "TDI-100", "대외비")
        doc, rev = make_std_doc(s, WI, author=u, grade="대외비", scope=({"item_seq": it},), proc_cd="TD61")
        assert ds.min_grade(s, WI, doc.doc_seq) == core.code("1511", "대외비")
        rev.sec_grade = core.code("1511", "사내")
        with pytest.raises(Invalid, match=r"대외비\) 이상"):
            ds.rev_submit(WI, rev.doc_rev_seq, session=s)


def test_licensor_origin_defaults_to_top_grade(db, make_user):  # 01 7.10 출처 라이선서 제공 = 기본 통제기술, 낮추려면 사유
    u = make_user("dc_author12", groups=["PRODCTL"])
    with db() as s:
        proc = mk_proc(s, "TD50")
        with as_user(u):
            doc = ds.std_doc_create(WI, "라이선서 문서", proc, session=s)
            rev = ds.rev_create(WI, doc.doc_seq, change_summary="x", data_origin="라이선서 제공", session=s)
            assert core.code_name(rev.sec_grade) == "통제기술"  # 기본값
            doc2 = ds.std_doc_create(WI, "라이선서 문서 2", proc, session=s)
            with pytest.raises(Invalid, match="사유"):
                ds.rev_create(WI, doc2.doc_seq, change_summary="x", sec_grade="사내", data_origin="라이선서 제공",
                              session=s)
            doc3 = ds.std_doc_create(WI, "라이선서 문서 3", proc, session=s)
            rev3 = ds.rev_create(WI, doc3.doc_seq, change_summary="x", sec_grade="사내", data_origin="라이선서 제공",
                                 grade_reason="발주처 승인(공문 2026-10-01)", session=s)
            assert core.code_name(rev3.sec_grade) == "사내"
        from mes.modules.sy.models import SyDataChangeLog

        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "md_std_doc_rev",
                                                       SyDataChangeLog.work_kind == "등급낮춤")).all()
        assert logs and "발주처 승인" in logs[-1].changes  # 데이터 변경 기록에 남는다


def test_extract_grade_rules(db, make_user):  # 01 5.19 발췌본 등급은 본문 등급 이하, 작업표준서만
    u = make_user("dc_author13", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=u, grade="대외비")
        ds.rev_set_extract(rev.doc_rev_seq, "extract.pdf", pdf(), "사내", session=s)
        assert core.code_name(rev.extract_grade) == "사내" and rev.extract_attach_group_seq
        assert core.code_name(att.attach_list(rev.extract_attach_group_seq, session=s)[0]["sec_grade"]) == "사내"
        with pytest.raises(Invalid, match="이하"):
            ds.rev_set_extract(rev.doc_rev_seq, "e2.pdf", pdf(), "통제기술", session=s)
        d2, r2 = make_std_doc(s, IS, author=u, proc_cd="TD70", grade="대외비")
        with pytest.raises(NotFound):  # 검사기준서 개정은 작업표준서 개정 키로 찾을 수 없다
            ds.rev_set_extract(r2.doc_rev_seq, "e.pdf", pdf(), "사내", session=s)
        # 본문 묶음에 올린 파일을 발췌본으로 옮긴다(01-19 [발췌본 지정])
        d3, r3 = make_std_doc(s, WI, author=u, proc_cd="TD53", grade="대외비")
        _, ser = att.attach_put(r3.attach_group_seq, [("x.pdf", pdf())], "대외비", "자사", "01", "md_std_doc_rev",
                                r3.doc_rev_seq, session=s)
        ds.rev_extract_from_body(r3.doc_rev_seq, ser[0], "사내", session=s)
        assert r3.extract_attach_group_seq and len(att.attach_list(r3.attach_group_seq, session=s)) == 1  # 본문에선 삭제 표시


# ---------------------------------------------------------------- 폐지·삭제


def test_obsolete_and_delete_rules(db, make_user):  # 01 5.19 유효 개정이 있는 문서는 삭제하지 않고 폐지
    author = make_user("dc_author14", groups=["PRODCTL"])
    boss = make_user("dc_boss14", groups=["WELDENG"])
    nobody = make_user("dc_none14")
    with db() as s:
        draft_doc, _ = make_std_doc(s, WI, author=author, proc_cd="TD54")
        ds.doc_delete(WI, draft_doc.doc_seq, session=s)  # 작성뿐인 문서는 지울 수 있다
        assert s.get(MdStdDoc, draft_doc.doc_seq) is None
        doc, rev = make_std_doc(s, WI, author=author)
        ds.rev_submit(WI, rev.doc_rev_seq, session=s)
        ds.rev_approve(WI, rev.doc_rev_seq, principal(boss), session=s)
        with pytest.raises(Conflict, match="폐지"):
            ds.doc_delete(WI, doc.doc_seq, session=s)
        with pytest.raises(Forbidden):
            ds.doc_obsolete(WI, doc.doc_seq, principal(nobody), session=s)
        ds.doc_obsolete(WI, doc.doc_seq, principal(boss), session=s)
        assert not doc.use_yn and doc.current_rev_seq is None and _status(rev) == "폐지" and rev.obsoleted_at


# ---------------------------------------------------------------- 도면


def test_drawing_flow(db, make_user):  # 01 5.20·7.10 도면: Rev는 설계가 정한 값, 검토 없이 작성 → 승인 → 유효
    reg = make_user("dc_reg1", groups=["PRODCTL"])
    boss = make_user("dc_boss15", groups=["PRODCTL"])
    qa = make_user("dc_qa15", groups=["QAMGR"])
    with db() as s:
        it = mk_item(s, "TDI-D1", "대외비")
        dwg = ds.dwg_create("TD-DWG-001", "시험 조립도", session=s)
        s.add(MdDrawingItem(dwg_seq=dwg.dwg_seq, item_seq=it))
        s.flush()
        with as_user(reg):
            with pytest.raises(Invalid, match="설계가 정한"):
                ds.rev_create(DWG, dwg.dwg_seq, session=s)
            with pytest.raises(Invalid, match=r"대외비\) 이상"):  # 연결 품목 등급 이상
                ds.rev_create(DWG, dwg.dwg_seq, rev_no="B", sec_grade="사내", session=s)
            dwg2 = ds.dwg_create("TD-DWG-002", "시험 조립도 2", session=s)
            s.add(MdDrawingItem(dwg_seq=dwg2.dwg_seq, item_seq=it))
            rev = ds.rev_create(DWG, dwg2.dwg_seq, rev_no="B", sec_grade="대외비", change_summary="초판", session=s)
        assert rev.rev_no == "B" and _status(rev) == "작성" and rev.registered_by == reg.user_seq
        with pytest.raises(Invalid, match="도면 파일"):
            ds.rev_approve(DWG, rev.dwg_rev_seq, principal(boss), session=s)
        att.attach_put(rev.attach_group_seq, [("d.pdf", pdf(pages=3))], "대외비", "자사", "01", "md_drawing_rev",
                       rev.dwg_rev_seq, session=s)
        with pytest.raises(Forbidden, match="작성자와 승인자"):
            ds.rev_approve(DWG, rev.dwg_rev_seq, principal(reg), session=s)
        with pytest.raises(Forbidden, match="MD.DWG.APPROVE"):
            ds.rev_approve(DWG, rev.dwg_rev_seq, principal(qa), session=s)
        with pytest.raises(Invalid, match="검토 단계가 없습니다"):
            ds.rev_submit(DWG, rev.dwg_rev_seq, session=s)
        ds.rev_approve(DWG, rev.dwg_rev_seq, principal(boss), session=s)
        assert _status(rev) == "유효" and dwg2.current_rev_seq == rev.dwg_rev_seq
        with as_user(reg):
            with pytest.raises(Conflict, match="이미 있는 Rev"):
                ds.rev_create(DWG, dwg2.dwg_seq, rev_no="B", session=s)
            assert ds.rev_create(DWG, dwg2.dwg_seq, rev_no="C", session=s).rev_no == "C"


# ---------------------------------------------------------------- 문서 찾기 (7.10 doc_for_pop)


def test_doc_for_pop_scoring(db, make_user, make_plant):  # 01 7.10 문서 찾기: 공정 후보, 값이 다르면 제외, 점수 4·2·1, 최고점 모두
    u = make_user("dc_author16", groups=["PRODCTL"])
    plant = make_plant("TP1")
    with db() as s:
        i1, i2 = mk_item(s, "TDI-201"), mk_item(s, "TDI-202")
        rt, rt2 = mk_routing(s, "TDCW"), mk_routing(s, "TDXX")
        wc, wc2 = mk_wc(s, "TDWC150", plant), mk_wc(s, "TDWC151", plant)
        docs = {}
        for title, scope in (("공정 일반", {}), ("워크센터 전용", {"wc_seq": wc}), ("유형 전용", {"routing_seq": rt}),
                             ("품목 전용", {"item_seq": i1}), ("품목 전용 2", {"item_seq": i1})):
            docs[title] = make_std_doc(s, WI, author=u, proc_cd="TD55", title=title, scope=(scope,))
            _live(s, *docs[title])
        _live(s, *make_std_doc(s, WI, author=u, proc_cd="TD56", title="다른 공정"))
        make_std_doc(s, WI, author=u, proc_cd="TD55", title="아직 작성", scope=({"item_seq": i1},))  # 작성 상태
        p55 = mk_proc(s, "TD55")
        names = lambda rows: sorted(r["title"] for r in rows)  # noqa: E731
        # 품목 1 → 점수 4인 두 문서가 모두(같은 점수 여럿이면 모두). 작성 상태 문서와 다른 공정 문서는 후보가 아니다
        assert names(core.doc_for_pop(i1, p55, wc, WI, rt, session=s)) == ["품목 전용", "품목 전용 2"]
        # 품목 2 → 품목 전용은 값이 달라 빠지고 유형 전용(2)·워크센터 전용(1)·일반(0) 중 유형 전용
        assert names(core.doc_for_pop(i2, p55, wc, WI, rt, session=s)) == ["유형 전용"]
        # 유형이 다르면 유형 전용도 빠져 워크센터 전용(1)이 이긴다
        assert names(core.doc_for_pop(i2, p55, wc, WI, rt2, session=s)) == ["워크센터 전용"]
        assert names(core.doc_for_pop(i2, p55, wc2, WI, rt2, session=s)) == ["공정 일반"]
        # 모르는 값(None)은 제외도 점수도 아니다: 범위에 값이 있는 문서는 점수 없이 후보로 남는다
        assert len(core.doc_for_pop(None, p55, None, WI, session=s)) == 5
        row = core.doc_for_pop(i2, p55, wc2, WI, rt2, session=s)[0]
        assert set(row) >= {"rev_seq", "doc_no", "rev_no", "title", "sec_grade", "has_extract"} and row["has_extract"] is False
        assert core.doc_for_pop(i1, mk_proc(s, "TD99"), wc, WI, session=s) == []
        assert core.doc_for_pop(i1, p55, wc, IS, session=s) == []  # 문서종류가 다르면 없다


def test_doc_for_pop_has_extract_and_effective_date(db, make_user):  # 01 7.10: has_extract, 시행일 전 개정은 후보가 아니다
    u = make_user("dc_author17", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=u, proc_cd="TD57", grade="대외비")
        ds.rev_set_extract(rev.doc_rev_seq, "e.pdf", pdf(), "사내", session=s)
        _live(s, doc, rev)
        p = mk_proc(s, "TD57")
        assert core.doc_for_pop(None, p, None, WI, session=s)[0]["has_extract"] is True
        rev.effective_from = clock.today() + timedelta(days=1)
        assert core.doc_for_pop(None, p, None, WI, session=s) == []


def test_doc_for_pop_drawings_by_item(db, make_user):  # 01 7.10 도면은 md_drawing_item으로 품목의 유효 도면
    u = make_user("dc_author18", groups=["PRODCTL"])
    with db() as s:
        it, other = mk_item(s, "TDI-301"), mk_item(s, "TDI-302")
        dwg = ds.dwg_create("TD-DWG-301", "도면", session=s)
        s.add(MdDrawingItem(dwg_seq=dwg.dwg_seq, item_seq=it))
        with as_user(u):
            rev = ds.rev_create(DWG, dwg.dwg_seq, rev_no="A", sec_grade="사내", session=s)
        assert core.doc_for_pop(it, None, None, DWG, session=s) == []  # 유효가 아니면 없다
        rev.status, dwg.current_rev_seq = core.code("1510", "유효"), rev.dwg_rev_seq
        got = core.doc_for_pop(it, None, None, DWG, session=s)
        assert [(r["doc_no"], r["rev_no"]) for r in got] == [("TD-DWG-301", "A")]
        assert core.doc_for_pop(other, None, None, DWG, session=s) == []
        assert core.doc_for_pop(None, None, None, DWG, session=s) == []


# ---------------------------------------------------------------- 그날 유효했던 개정 (doc_list)


def test_doc_list_effective_on_date(db, make_user):  # 01 9.5 doc_list: 그날 유효했던 개정
    author = make_user("dc_author19", groups=["PRODCTL"])
    boss = make_user("dc_boss19", groups=["WELDENG"])
    with db() as s:
        p = mk_proc(s, "TD58")
        doc, rev0 = make_std_doc(s, WI, author=author, proc_cd="TD58")
        rev0.effective_from = date(2026, 11, 2)
        ds.rev_submit(WI, rev0.doc_rev_seq, session=s)
        with clock.freeze(datetime(2026, 11, 2, 9, 0)):
            ds.rev_approve(WI, rev0.doc_rev_seq, principal(boss), session=s)
        with as_user(author):
            rev1 = ds.rev_create(WI, doc.doc_seq, change_summary="개정", effective_from=date(2027, 1, 10), session=s)
        _add_body(s, rev1)
        ds.rev_submit(WI, rev1.doc_rev_seq, session=s)
        with clock.freeze(datetime(2027, 1, 10, 9, 0)):
            ds.rev_approve(WI, rev1.doc_rev_seq, principal(boss), session=s)

        def at(d):
            return [(r["doc_no"], r["rev_no"], r["attach_group_seq"]) for r in core.doc_list(WI, proc_seq=p, at=d, session=s)]

        assert at(date(2026, 11, 1)) == []  # 시행 전
        assert at(date(2026, 12, 15)) == [(doc.doc_no, "0", rev0.attach_group_seq)]
        assert at(datetime(2027, 1, 9, 23, 0)) == [(doc.doc_no, "0", rev0.attach_group_seq)]
        assert at(date(2027, 1, 10)) == [(doc.doc_no, "1", rev1.attach_group_seq)]  # 바뀐 날은 새 개정
        assert at(date(2027, 3, 1)) == [(doc.doc_no, "1", rev1.attach_group_seq)]
        assert core.doc_list(WI, proc_seq=mk_proc(s, "TD59"), at=date(2027, 3, 1), session=s) == []  # 다른 공정
        assert core.doc_list(IS, proc_seq=p, at=date(2027, 3, 1), session=s) == []


def test_doc_rev_get_and_open_url(db, make_user):  # 01 9.5 doc_rev_get, doc_open_url
    u = make_user("dc_author20", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=u, grade="대외비")
        got = core.doc_rev_get(WI, rev.doc_rev_seq, session=s)
        assert got["doc_no"] == doc.doc_no and got["attach_group_seq"] == rev.attach_group_seq
        assert got["effective_from"] == rev.effective_from and core.code_name(got["sec_grade"]) == "대외비"
        with pytest.raises(NotFound):
            core.doc_rev_get(IS, rev.doc_rev_seq, session=s)  # 종류가 다르면 없는 개정
        url = core.doc_open_url(WI, rev.doc_rev_seq, "작업지시 202612160004", session=s)
        assert "P01-04" in url and f"rev={rev.doc_rev_seq}" in url
        with pytest.raises(Invalid):
            core.doc_rev_get("없는종류", 1, session=s)


# ---------------------------------------------------------------- P01-04 뷰어 처리 (5.38·7.10)


@pytest.fixture()
def viewer_world(db, make_user):
    """유효한 대외비 작업표준서(발췌본 사내) + 도면, 보는 사람 둘: 내부 직원, 외부직원."""
    author = make_user("dv_author", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, WI, author=author, proc_cd="TD60", grade="대외비")
        ds.rev_set_extract(rev.doc_rev_seq, "extract.pdf", pdf("발췌본"), "사내", session=s)
        _live(s, doc, rev)
        it = mk_item(s, "TDI-401", "대외비")
        dwg = ds.dwg_create("TD-DWG-401", "도면 401", session=s)
        s.add(MdDrawingItem(dwg_seq=dwg.dwg_seq, item_seq=it))
        with as_user(author):
            drev = ds.rev_create(DWG, dwg.dwg_seq, rev_no="B", sec_grade="대외비", session=s)
        att.attach_put(drev.attach_group_seq, [("d.pdf", pdf(pages=4))], "대외비", "자사", "01", "md_drawing_rev",
                       drev.dwg_rev_seq, session=s)
        drev.status, dwg.current_rev_seq = core.code("1510", "유효"), drev.dwg_rev_seq
        ids = dict(proc=mk_proc(s, "TD60"), item=it, rev=rev.doc_rev_seq, drev=drev.dwg_rev_seq)
    return {"insider": make_user("dv_in"), "ext": make_user("dv_ext", ext=True, groups=["WORKER"]), **ids}


def _denied(s):
    return [x for x in s.scalars(select(SyDocViewLog)) if core.code_name(x.result) == "거부"]


def test_viewer_list_results(db, viewer_world):  # 01 7.10·5.38 목록의 열람 판정: 허용·발췌본·거부 + 워터마크 문구
    w = viewer_world
    with db() as s:
        rows = ds.doc_viewer_list(w["item"], w["proc"], None, None, w["insider"].worker_seq, session=s)
        by_kind = {r["doc_kind"]: r for r in rows}
        wi, dwg = by_kind["작업표준서"], by_kind["도면"]
        assert wi["view_result"] == "허용" and wi["sec_grade"] == "대외비" and wi["page_count"] == 2 and wi["rev"] == "0"
        assert wi["watermark"]  # 문구: {회사} {사번} {성명} {일시} {단말}
        assert dwg["view_result"] == "허용" and dwg["page_count"] == 4 and dwg["sheets"] == ["1", "2", "3", "4"]
        assert "검사기준서" not in by_kind  # 맥락에 맞는 문서가 있는 종류만
        # 외부직원(상한 사내): 작업표준서는 발췌본만, 도면은 거부
        ext = {r["doc_kind"]: r for r in ds.doc_viewer_list(w["item"], w["proc"], None, None, w["ext"].worker_seq, session=s)}
        assert ext["작업표준서"]["view_result"] == "발췌본" and ext["작업표준서"]["page_count"] == 2
        assert ext["도면"]["view_result"] == "거부" and ext["도면"]["reason"] == "열람 등급 초과"
        assert "watermark" not in ext["도면"]
        only = ds.doc_viewer_list(w["item"], w["proc"], None, "도면", w["insider"].worker_seq, session=s)
        assert [r["doc_kind"] for r in only] == ["도면"]
        # 거부는 목록을 만들 때 기록한다(같은 사람·문서는 10분에 한 번)
        denied = _denied(s)
        assert len(denied) == 1 and denied[0].doc_rev_seq == w["drev"] and denied[0].worker_seq == w["ext"].worker_seq
        ds.doc_viewer_list(w["item"], w["proc"], None, "도면", w["ext"].worker_seq, session=s)
        assert len(_denied(s)) == 1


def test_page_image_allowed_logs_and_watermark(db, viewer_world):  # 01 7.10 그리기: PNG + 워터마크, 열 때 한 줄·닫을 때 본 쪽
    w = viewer_world
    with db() as s:
        page = ds.doc_page_image(WI, w["rev"], 1, w["insider"].worker_seq, ctx="작업지시 202612160004", session=s)
        assert page.png[:4] == b"\x89PNG" and page.page_count == 2 and page.result == "허용" and page.watermark
        from plant_common import attach as attachmod

        from mes.modules.sy import doc_render

        rev = s.get(MdStdDocRev, w["rev"])
        plain, _ = doc_render.render_page(attachmod.read_file(rev.attach_group_seq, 1, session=s)[1], "body.pdf", 1, 150,
                                          None)
        assert page.png != plain  # 워터마크가 들어갔다
        ds.doc_page_image(WI, w["rev"], 2, w["insider"].worker_seq, ctx="작업지시 202612160004", session=s)
        logs = [x for x in s.scalars(select(SyDocViewLog)) if x.doc_rev_seq == w["rev"]]
        assert len(logs) == 1 and logs[0].pages_viewed == "1,2" and core.code_name(logs[0].result) == "보기"
        assert logs[0].ctx_ref == "작업지시 202612160004" and core.code_name(logs[0].channel) == "POP"
        assert logs[0].watermark_text == page.watermark and core.code_name(logs[0].doc_kind) == WI
        # 도면의 시트 = 쪽
        assert ds.doc_page_image(DWG, w["drev"], 1, w["insider"].worker_seq, sheet="3", session=s).page_count == 4
        with pytest.raises(NotFound):
            ds.doc_page_image(WI, w["rev"], 3, w["insider"].worker_seq, session=s)


def test_page_image_denied_for_external_and_logged(db, viewer_world):  # 01 7.10 외부직원 대외비 도면은 거부(기록)
    w = viewer_world
    with db() as s:
        with pytest.raises(Forbidden, match="열람 등급 초과"):
            ds.doc_page_image(DWG, w["drev"], 1, w["ext"].worker_seq, session=s)
        log = [x for x in s.scalars(select(SyDocViewLog)) if x.doc_rev_seq == w["drev"]][-1]
        assert core.code_name(log.result) == "거부" and log.deny_reason == "열람 등급 초과"


def test_page_image_extract_needs_foreman_token(db, viewer_world):  # 01 7.10 외부직원 발췌본: 반장 확인 토큰 + 워터마크에 반장 사번
    w = viewer_world
    with db() as s:
        # 토큰 검사 자리가 비어 있으면(POP 반장 확인이 아직 없다) 발췌본은 열리지 않는다
        with pytest.raises(Forbidden, match="반장 확인"):
            ds.doc_page_image(WI, w["rev"], 1, w["ext"].worker_seq, confirm_token="tok", session=s)
        with pytest.raises(Forbidden):
            ds.doc_page_image(WI, w["rev"], 1, w["ext"].worker_seq, session=s)
        foreman = w["insider"].worker_seq
        orig_verifier = ds.EXTRACT_TOKEN_VERIFIER
        ds.EXTRACT_TOKEN_VERIFIER = lambda token, rev_seq, worker: (
            foreman if (token == "good" and worker == w["ext"].worker_seq) else None)
        try:
            with pytest.raises(Forbidden):
                ds.doc_page_image(WI, w["rev"], 1, w["ext"].worker_seq, confirm_token="bad", session=s)
            page = ds.doc_page_image(WI, w["rev"], 1, w["ext"].worker_seq, confirm_token="good", ctx="검사 QI-1",
                                     session=s)
        finally:
            ds.EXTRACT_TOKEN_VERIFIER = orig_verifier
        assert page.result == "발췌본" and page.png[:4] == b"\x89PNG" and "확인 " in page.watermark
        log = [x for x in s.scalars(select(SyDocViewLog)) if core.code_name(x.result) == "발췌본보기"][-1]
        assert log.foreman_worker_seq == foreman and log.worker_seq == w["ext"].worker_seq and "확인" in log.watermark_text
        assert core.code_name(log.sec_grade) == "사내"  # 그때의 등급 = 발췌본 등급
