"""05 검사(`qi`)가 다른 문서에 주는 처리 검사(9.4절). 읽기 처리(`insp_get`, `trv_get`)는 구현했고, 판정·묶음 처리는 서명만 있다
(뒤 에이전트가 구현하며 이 시험을 바꾼다)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from plant_common.codes import code

from mes.modules.md.models import MdDefectType, MdInspItem
from mes.modules.qi import services as qi
from mes.modules.qi.models import (
    QiHydro, QiHydroStep, QiInsp, QiInspGauge, QiInspItem, QiItp, QiItpAct, QiItpPointRun, QiNde, QiNdeJoint, QiTrv,
)
from sqlalchemy import select

from ..wo.helpers import make_plan, make_wo

NOW = datetime(2027, 1, 11, 10, 0, 0)


def _insp(s, plan, wo, no, *, form="공정검사", party="자체", status="확정", judge="합격", link=None, **kw) -> QiInsp:
    v = dict(insp_no=no, plant_seq=plan.plant_seq, insp_date=date(2027, 1, 11), insp_form=code("5512", form, session=s),
             mode=code("5511", "검사원", session=s), stage=code("5510", "해당없음", session=s), wo_seq=wo.wo_seq, plan_seq=plan.plan_seq,
             proc_seq=wo.proc_seq, insp_party=code("6032", party, session=s), report_no=no, status=code("5509", status, session=s),
             judge=code("6034", judge, session=s) if judge else None, link_insp_seq=link, sec_grade=plan.sec_grade,
             data_origin=plan.data_origin)
    v.update(kw)
    r = QiInsp(**v)
    s.add(r)
    s.flush()
    return r


def test_insp_get_full(db):  # 05 9.4 insp_get: 머리 + 항목 + 계측기 + NDE + 이음 + 수압 + 연결 기록
    with db() as s:
        plan = make_plan(s, "T-QI-0001")
        wo = make_wo(s, plan, "T0QI00000001", "P70")
        i1 = _insp(s, plan, wo, "QI-T-00001", form="비파괴검사", attach_group_seq=77)
        item = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == "RT")).one()
        dt = s.scalars(select(MdDefectType).where(MdDefectType.defect_type_name == "융합불량")).one()
        s.add(QiInspItem(insp_seq=i1.insp_seq, insp_item_seq=item.insp_item_seq, sort_no=1, result_value="29/30",
                         item_judge=code("6034", "불합격", session=s), joint_pass=29, joint_fail=1, joint_exempt=0))
        s.add(QiInspGauge(insp_seq=i1.insp_seq, gauge_seq=1, gauge_no="T-XR-1", valid_at_use=True, due_date_at_use=date(2027, 6, 30),
                          use_role="촬영 장비"))
        s.add(QiNde(insp_seq=i1.insp_seq, insp_item_seq=item.insp_item_seq, media_kind=code("5513", "필름", session=s),
                    extent_pct=Decimal("100"), reader_level=code("5523", "Level II", session=s)))
        for no, judge in (("T-J-002", "합격"), ("T-J-001", "불합격")):
            s.add(QiNdeJoint(insp_seq=i1.insp_seq, joint_seq=int(no[-1]), repair_rev=0, joint_no=no,
                             stage=code("5510", "해당없음", session=s),
                             judge=code("5514", judge, session=s),
                             defect_type_seq=dt.defect_type_seq if judge == "불합격" else None, ind_location="용접부 3시", ind_size_mm=Decimal("4.5")))
        i2 = _insp(s, plan, wo, "QI-T-00002", party="공인검사원", mode_cd=None, link=i1.insp_seq) if False else \
            _insp(s, plan, wo, "QI-T-00002", party="공인검사원", link=i1.insp_seq, mode=code("5511", "입회확인", session=s))
        h = _insp(s, plan, wo, "QI-T-00003", form="수압시험")
        s.add(QiHydro(insp_seq=h.insp_seq, target_item_seq=item.insp_item_seq, mawp_mpa=Decimal("10"), factor=Decimal("1.5"),
                      test_mpa=Decimal("15"), medium="물"))
        s.add(QiHydroStep(insp_seq=h.insp_seq, step_no=1, at=NOW, pressure_mpa=Decimal("5"), note="1단계"))
        s.flush()

        a = qi.insp_get(i1.insp_seq, session=s)
        assert a["insp_no"] == "QI-T-00001" and a["insp_form_name"] == "비파괴검사" and a["status_name"] == "확정"
        assert a["judge_name"] == "합격" and a["insp_party_name"] == "자체" and a["mode_name"] == "검사원"
        assert a["wo_no"] == "T0QI00000001" and a["erp_plan_no"] == "T-QI-0001" and a["proc_cd"] == "P70" and a["proc_name"]
        assert a["attach_group_seq"] == 77 and a["insp_date"] == date(2027, 1, 11)
        assert [(x["insp_item_cd"], x["item_judge_name"], x["joint_fail"]) for x in a["items"]] == [("RT", "불합격", 1)]
        assert a["gauges"][0]["gauge_no"] == "T-XR-1" and a["gauges"][0]["valid_at_use"] is True
        assert a["nde"]["media_kind_name"] == "필름" and a["nde"]["reader_level_name"] == "Level II"
        assert [j["joint_no"] for j in a["nde_joints"]] == ["T-J-001", "T-J-002"]  # 이음번호 순
        assert a["nde_joints"][0]["judge_name"] == "불합격" and a["nde_joints"][0]["defect_type_name"] == "융합불량"
        assert a["hydro"] is None and a["hydro_steps"] == []
        assert [(x["relation"], x["insp_no"], x["insp_party_name"]) for x in a["linked"]] == [("입회확인", "QI-T-00002", "공인검사원")]

        b = qi.insp_get("QI-T-00002", session=s)  # str = 검사번호
        assert b["insp_seq"] == i2.insp_seq and b["nde"] is None and b["nde_joints"] == []
        assert [(x["relation"], x["insp_no"]) for x in b["linked"]] == [("자체검사", "QI-T-00001")]

        c = qi.insp_get("QI-T-00003", session=s)
        assert c["hydro"]["test_mpa"] == Decimal("15") and c["hydro_steps"][0]["note"] == "1단계" and c["nde"] is None
        assert qi.insp_get(999999, session=s) is None and qi.insp_get("NOPE", session=s) is None and qi.insp_get(None, session=s) is None


def _itp(s, plan, no="ITP-T-0001"):
    itp = QiItp(itp_no=no, plan_seq=plan.plan_seq, plant_seq=plan.plant_seq, tpl_seq=1, rev_no=0,
                status=code("5501", "확정", session=s), item_seq=plan.item_seq, sec_grade=plan.sec_grade, data_origin=plan.data_origin)
    s.add(itp)
    s.flush()
    return itp


def test_trv_get(db):  # 05 9.4 trv_get: ITP가 없으면 None, 있으면 이동표 상태와 아직 끝나지 않은 포인트
    with db() as s:
        plan = make_plan(s, "T-QI-0002")
        assert qi.trv_get(plan.plan_seq, session=s) is None
        wo = make_wo(s, plan, "T0QI00000002", "P50")
        itp = _itp(s, plan)
        act = QiItpAct(itp_seq=itp.itp_seq, sort_no=20, act_name="마킹 이기 확인", act_kind=code("5503", "자재확인", session=s),
                       proc_seq=wo.proc_seq, block_target=code("5504", "이음 단위", session=s), added_rev=0, is_void=False)
        void = QiItpAct(itp_seq=itp.itp_seq, sort_no=30, act_name="무효 행", act_kind=code("5503", "서류검토", session=s),
                        block_target=code("5504", "없음", session=s), added_rev=0, is_void=True)
        s.add_all([act, void])
        s.flush()
        for a, party, status in ((act, "자체", "완료"), (act, "공인검사원", "요청"), (void, "자체", "미도래")):
            s.add(QiItpPointRun(act_seq=a.act_seq, insp_party=code("6032", party, session=s), point_kind=code("5502", "H", session=s),
                                wo_seq=wo.wo_seq, status=code("5505", status, session=s)))
        s.flush()
        t = qi.trv_get(plan.plan_seq, session=s)
        assert t["itp_no"] == "ITP-T-0001" and t["rev"] == 0 and t["trv_status"] == "진행" and t["confirmed_at"] is None
        assert t["print_attach_group_seq"] is None
        assert [(m["act_no"], m["insp_party_name"], m["status_name"], m["wo_no"]) for m in t["missing"]] == [(20, "공인검사원", "요청", "T0QI00000002")]
        s.add(QiTrv(itp_seq=itp.itp_seq, trv_status="확인완료", confirmed_by=1, confirmed_at=NOW, print_attach_group_seq=55, print_rev=0))
        s.flush()
        t = qi.trv_get(plan.plan_seq, session=s)
        assert t["trv_status"] == "확인완료" and t["confirmed_at"] == NOW and t["print_attach_group_seq"] == 55


def test_signature_only_functions_raise_not_implemented(db):  # 서명만 둔 처리 (뒤 에이전트가 구현하며 이 시험을 바꾼다)
    # hold_check·insp_points는 2026-12-09 구현(test_hold_check.py·test_points.py). 없는 작업지시: hold_check는 QiReject, insp_points는 빈 목록
    with db() as s:
        with pytest.raises(qi.QiReject):
            qi.hold_check(987654, session=s)
        assert qi.insp_points(987654, session=s) == []
        # insp_book_items는 2026-12-09 구현(test_book_items.py). 기록이 없는 범위는 빈 목록들
        out = qi.insp_book_items({"unit_no": "X"}, session=s)
        assert set(out) == {"nde_reports", "hydro_reports", "proc_reports", "ncr_reports", "calib_certs", "travelers", "itps"}
        assert all(v == [] for v in out.values())


def test_signatures_match_design():  # 05 9.4: 이름·인자 이름·순서는 설계서 글자 그대로, 끝에 `*, session=None`
    import inspect

    def sig(fn):
        return [(p.name, p.kind.name) for p in inspect.signature(fn).parameters.values()]

    assert sig(qi.hold_check) == [("wo_seq", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY")]
    assert sig(qi.insp_points) == [("wo_seq", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY")]
    assert sig(qi.insp_get) == [("insp_seq", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY")]
    assert sig(qi.insp_book_items) == [("scope", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY")]
    assert sig(qi.trv_get) == [("plan_seq", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY")]
