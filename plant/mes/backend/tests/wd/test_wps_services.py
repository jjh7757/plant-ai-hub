"""04 WPS·PQR 처리(`wd/wps_services.py`): 7.1절 개정·유효 규칙, 7.2절 WPS 대조, P번호 찾기."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.sy.models import SyUser
from mes.modules.wd import wps_services as ws
from mes.modules.wo.models import WoWorkorder
from mes.modules.wd.models import WdPnoMap, WdPqr, WdWps, WdWpsChange, WdWpsCombo, WdWpsLayer, WdWpsRev

from ..md.docs_util import as_user, principal
from ..wo.helpers import crew_of
from .helpers import make_joint, make_pqr, make_wps

TODAY = date(2027, 1, 18)


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("sv_edit", groups=["WELDENG"], plant="P1"), "edit2": make_user("sv_edit2", groups=["WELDENG"], plant="P1"),
            "qa": make_user("sv_qa", groups=["QAMGR"], plant="P1"), "qa2": make_user("sv_qa2", groups=["QAMGR"], plant="P1"),
            "view": make_user("sv_view", groups=["VIEWER"], plant="P1")}


def P(u):
    return principal(u)


def st(s, rev):
    return ws.code_name(rev.status, session=s)


def new_wps(s, users, wps_no="WPS-TN1", **over):
    """작성자 edit이 만든 WPS 첫 개정(작성) — 조합·층은 `rev_save_children`으로 채운다."""
    data = {"wps_no": wps_no, "title": "시험 WPS", "joint_design": "V형 60°", "positions": "1g, 2G,5G"}
    data.update(over)
    with as_user(users["edit"]):
        return ws.wps_create(data, session=s)


def fill(s, rev, pqr, users):
    with as_user(users["edit"]):
        ws.rev_save_children(rev, combos=[{"_state": "A", "p_no_a": "1", "p_no_b": "1", "thk_min_mm": Decimal("3"), "thk_max_mm": Decimal("25"),
                                           "filler_spec": "SFA-5.18", "filler_class": "ER70S-2", "f_no": "6", "preheat_min_c": 10,
                                           "interpass_max_c": 250, "pqr_seq": pqr.pqr_seq}],
                             layers=[{"_state": "A", "layer_kind": "루트", "process": "GTAW"}, {"_state": "A", "layer_kind": "캡", "process": "SMAW"}],
                             session=s)


def upload(s, group, table, seq):
    from mes.modules.sy import attach_services as att

    from ..md.docs_util import pdf

    att.attach_put(group, [("w.pdf", pdf())], "사내", "자사", "04", table, seq, session=s)


# ---------------------------------------------------------------- 7.1 PQR


def test_pqr_create_defaults_and_duplicate(db, users):  # 04 7.1·5.10: 번호는 사람이 넣고 중복은 막는다. 등급 기본 대외비·출처 자사, 파일 묶음이 같이 생긴다
    with db() as s:
        base = {"pqr_no": "PQR-TN1", "test_date": date(2026, 5, 1), "processes": "gtaw", "base_spec_a": "SA-516", "base_spec_b": "SA-516",
                "p_no_a": "1", "p_no_b": "1", "thk_mm": Decimal("12"), "filler_class": "ER70S-2", "test_summary": "합격"}
        with as_user(users["edit"]):
            r = ws.pqr_create(base, session=s)
        assert st(s, r) == "작성" and r.processes == "GTAW" and ws.code_name(r.sec_grade, session=s) == "대외비"
        assert ws.code_name(r.data_origin, session=s) == "자사" and r.attach_group_seq
        with pytest.raises(Conflict):
            ws.pqr_create(base, session=s)
        with pytest.raises(Invalid) as e:
            ws.pqr_create({**base, "pqr_no": "PQR-TN2", "processes": "XYZ", "thk_mm": Decimal("0")}, session=s)
        assert {x.field for x in e.value.errors} == {"processes", "thk_mm"}
        with pytest.raises(Invalid) as e:
            ws.pqr_create({"pqr_no": "PQR-TN3"}, session=s)
        assert {"test_date", "processes", "p_no_a", "thk_mm", "test_summary"} <= {x.field for x in e.value.errors}


def test_pqr_certify_four_eyes_and_file(db, users):  # 04 7.1 네 눈: 넣은 사람과 인증하는 사람은 달라야 한다. 파일이 있어야 한다
    with db() as s:
        base = {"pqr_no": "PQR-TN4", "test_date": date(2026, 5, 1), "processes": "GTAW", "base_spec_a": "A", "base_spec_b": "A", "p_no_a": "1",
                "p_no_b": "1", "thk_mm": Decimal("12"), "filler_class": "ER70S-2", "test_summary": "합격"}
        with as_user(users["qa"]):
            r = ws.pqr_create(base, session=s)
        with pytest.raises(Forbidden):  # 기능 권한 없음(용접관리는 인증하지 못한다)
            ws.pqr_certify(r.pqr_seq, P(users["edit"]), session=s)
        with pytest.raises(Forbidden) as e:  # 넣은 사람 본인
            ws.pqr_certify(r.pqr_seq, P(users["qa"]), session=s)
        assert "달라야" in e.value.message
        with pytest.raises(Invalid) as e:  # 파일 없음
            ws.pqr_certify(r.pqr_seq, P(users["qa2"]), session=s)
        assert "파일" in e.value.message
        upload(s, r.attach_group_seq, "wd_pqr", r.pqr_seq)
        ws.pqr_certify(r.pqr_seq, P(users["qa2"]), session=s)
        assert st(s, r) == "승인" and r.certified_by == users["qa2"].user_seq and r.certified_at
        with pytest.raises(Conflict):  # 이미 인증됨
            ws.pqr_certify(r.pqr_seq, P(users["qa2"]), session=s)


def test_pqr_certified_cannot_be_edited_or_deleted(db, users):  # 04 5.10 규칙 ②: 인증된 PQR은 고칠 수 없다(시험 기록)
    with db() as s:
        r = make_pqr(s, "PQR-TN5")
        assert ws.pqr_update(r, {"thk_mm": Decimal("10")}, session=s) is r  # 바뀐 것이 없는 호출도 아니고 값은 같은 호출
        with pytest.raises(Conflict):
            ws.pqr_update(r, {"thk_mm": Decimal("11")}, session=s)
        with pytest.raises(Conflict):
            ws.pqr_delete(r.pqr_seq, session=s)
        d = make_pqr(s, "PQR-TN5D", status="작성")
        ws.pqr_update(d, {"thk_mm": Decimal("11"), "p_no_a": "5a"}, session=s)
        assert d.thk_mm == Decimal("11") and d.p_no_a == "5A"
        ws.pqr_delete(d.pqr_seq, session=s)
        assert s.get(WdPqr, d.pqr_seq) is None


def test_pqr_abolish_blocked_by_live_wps(db, users):  # 04 5.10 규칙 ②: 폐지된 PQR을 쓰는 유효 WPS 조합이 있으면 막는다
    with db() as s:
        h = make_wps(s, "WPS-TN6", status="유효")
        free = make_pqr(s, "PQR-TN6F")
        with pytest.raises(Conflict) as e:
            ws.pqr_abolish(h.pqr.pqr_seq, P(users["qa"]), session=s)
        assert "WPS-TN6" in e.value.message
        with pytest.raises(Forbidden):
            ws.pqr_abolish(free.pqr_seq, P(users["edit"]), session=s)
        ws.pqr_abolish(free.pqr_seq, P(users["qa"]), session=s)
        assert st(s, free) == "폐지"
        with pytest.raises(Conflict):  # 작성 PQR은 폐지하지 않고 삭제한다
            ws.pqr_abolish(make_pqr(s, "PQR-TN6D", status="작성").pqr_seq, P(users["qa"]), session=s)
        assert [u["wps_no"] for u in ws.pqr_users(h.pqr.pqr_seq, session=s)] == ["WPS-TN6"]


# ---------------------------------------------------------------- 7.1 WPS 개정 흐름


def test_create_normalizes_and_rejects_duplicates(db, users):  # 04 5.9: 자세 정리, WPS 번호·Rev 중복 불가, 필수 칸
    with db() as s:
        w, rev = new_wps(s, users)
        assert rev.positions == "1G,2G,5G" and rev.rev_no == "0" and st(s, rev) == "작성" and w.current_rev_seq is None
        assert ws.code_name(rev.sec_grade, session=s) == "사내" and rev.written_by == users["edit"].user_seq and rev.attach_group_seq
        with pytest.raises(Conflict):
            new_wps(s, users)
        with pytest.raises(Invalid) as e:
            new_wps(s, users, wps_no="WPS-TN1B", positions="가나")
        assert e.value.errors[0].field == "positions"
        with pytest.raises(Invalid) as e:
            ws.wps_create({"wps_no": "", "title": ""}, session=s)
        assert {"wps_no", "title", "joint_design", "positions"} <= {x.field for x in e.value.errors}
        ws.rev_update(rev, {"rev_no": "0"}, session=s)  # 같은 값으로 고치는 호출은 아무 일도 없다
        h = make_wps(s, "WPS-TN1C", rev_no="1", status="유효")
        r2 = make_wps(s, wps=h.wps, rev_no="2", status="작성", pqr=h.pqr)
        with pytest.raises(Conflict):  # 같은 WPS의 Rev 중복 불가
            ws.rev_update(r2.rev, {"rev_no": "1"}, session=s)


def test_children_processes_and_unique_layer(db, users):  # 04 5.9 탭 [층]: 같은 층구분은 하나, 프로세스는 층에서 모은다. 조합 번호는 서버가 1부터
    with db() as s:
        _, rev = new_wps(s, users)
        pqr = make_pqr(s, "PQR-TN7")
        fill(s, rev, pqr, users)
        assert rev.processes == "GTAW+SMAW"
        combos = list(s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq)))
        assert [c.combo_no for c in combos] == [1]
        with as_user(users["edit"]):
            ws.rev_save_children(rev, combos=[{"_state": "A", "combo_no": 99, "p_no_a": "1", "p_no_b": "5a", "thk_min_mm": 1, "thk_max_mm": 2,
                                               "filler_spec": "x", "filler_class": "y", "f_no": "6", "preheat_min_c": 1, "interpass_max_c": 2,
                                               "pqr_seq": pqr.pqr_seq}], session=s)
        assert [c.combo_no for c in s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsCombo.combo_no))] == [1, 2]
        assert s.scalars(select(WdWpsCombo).where(WdWpsCombo.combo_no == 2, WdWpsCombo.wps_rev_seq == rev.wps_rev_seq)).one().p_no_b == "5A"
        with pytest.raises(Invalid) as e:
            ws.rev_save_children(rev, layers=[{"_state": "A", "layer_kind": "루트", "process": "SMAW"}], session=s)
        assert "같은 층구분" in e.value.message


def test_combo_requires_certified_pqr(db, users):  # 04 7.1 조합의 PQR·5.10 규칙 ①: 인증 전 PQR은 WPS 조합에 고를 수 없다
    with db() as s:
        _, rev = new_wps(s, users)
        draft = make_pqr(s, "PQR-TN8", status="작성")
        row = {"_state": "A", "p_no_a": "1", "p_no_b": "1", "thk_min_mm": 1, "thk_max_mm": 5, "filler_spec": "S", "filler_class": "C",
               "f_no": "6", "preheat_min_c": 1, "interpass_max_c": 2}
        with pytest.raises(Invalid) as e:
            ws.rev_save_children(rev, combos=[{**row, "pqr_seq": draft.pqr_seq}], session=s)
        er = e.value.errors[0]
        assert (er.block, er.row, er.field) == ("combo", 0, "pqr_seq")
        with pytest.raises(Invalid) as e:
            ws.rev_save_children(rev, combos=[{**row, "thk_max_mm": 0}], session=s)
        assert {x.field for x in e.value.errors} == {"thk_max_mm", "pqr_seq"}


def test_submit_requires_layers_combos_pqr_and_file(db, users):  # 04 7.1 조합의 PQR: 조합마다 인증된 PQR이 있어야 한다 + 본문 파일
    with db() as s:
        _, rev = new_wps(s, users)
        with pytest.raises(Invalid) as e:
            ws.rev_submit(rev.wps_rev_seq, session=s)
        assert "층" in e.value.message and "조합" in e.value.message and "본문 파일" in e.value.message
        pqr = make_pqr(s, "PQR-TN9")
        fill(s, rev, pqr, users)
        upload(s, rev.attach_group_seq, "wd_wps_rev", rev.wps_rev_seq)
        ws.rev_submit(rev.wps_rev_seq, session=s)
        assert st(s, rev) == "검토"
        with pytest.raises(Conflict):
            ws.rev_submit(rev.wps_rev_seq, session=s)


def test_approve_four_eyes_and_function(db, users):  # 04 7.1 네 눈: WPS 승인은 작성한 사람과 달라야 하고 `WD.WPS.APPROVE`(품질책임자)
    with db() as s:
        _, rev = new_wps(s, users)
        fill(s, rev, make_pqr(s, "PQR-TN10"), users)
        upload(s, rev.attach_group_seq, "wd_wps_rev", rev.wps_rev_seq)
        with pytest.raises(Conflict):  # 작성은 아직 검토 전
            ws.rev_approve(rev.wps_rev_seq, P(users["qa"]), session=s)
        ws.rev_submit(rev.wps_rev_seq, session=s)
        with pytest.raises(Forbidden):
            ws.rev_approve(rev.wps_rev_seq, P(users["edit2"]), session=s)  # 용접관리는 승인하지 못한다
        rev.written_by = users["qa"].user_seq  # 품질책임자가 작성한 개정은 그 사람이 승인하지 못한다
        with pytest.raises(Forbidden) as e:
            ws.rev_approve(rev.wps_rev_seq, P(users["qa"]), session=s)
        assert "달라야" in e.value.message
        out = ws.rev_approve(rev.wps_rev_seq, P(users["qa2"]), today=TODAY, session=s)
        assert st(s, out) == "유효" and out.approved_by == users["qa2"].user_seq and out.approved_at
        assert s.get(WdWps, rev.wps_seq).current_rev_seq == rev.wps_rev_seq


def test_reject_returns_to_draft(db, users):  # 04 5.9 [반려]: 검토 → 작성, 권한은 `WD.WPS.APPROVE`
    with db() as s:
        _, rev = new_wps(s, users)
        fill(s, rev, make_pqr(s, "PQR-TN11"), users)
        upload(s, rev.attach_group_seq, "wd_wps_rev", rev.wps_rev_seq)
        with pytest.raises(Conflict):
            ws.rev_reject(rev.wps_rev_seq, P(users["qa"]), session=s)
        ws.rev_submit(rev.wps_rev_seq, session=s)
        with pytest.raises(Forbidden):
            ws.rev_reject(rev.wps_rev_seq, P(users["edit"]), session=s)
        ws.rev_reject(rev.wps_rev_seq, P(users["qa"]), session=s)
        assert st(s, rev) == "작성"


def test_required_change_needs_new_pqr(db, users):  # 04 7.1 필수 변수: 필수·추가필수 변경은 받치는 새 PQR이 있어야 승인할 수 있다. 비필수는 PQR 없이
    with db() as s:
        _, rev = new_wps(s, users)
        pqr = make_pqr(s, "PQR-TN12")
        fill(s, rev, pqr, users)
        new_pqr = make_pqr(s, "PQR-TN12N")
        with pytest.raises(Invalid) as e:  # 저장 때 먼저 걸린다
            ws.rev_save_children(rev, changes=[{"_state": "A", "item": "예열 하한", "var_kind": "필수", "before_text": "10", "after_text": "5"}], session=s)
        er = e.value.errors[0]
        assert (er.block, er.row, er.field) == ("change", 0, "pqr_seq")
        ws.rev_save_children(rev, changes=[{"_state": "A", "item": "기법", "var_kind": "비필수", "before_text": "a", "after_text": "b"},
                                          {"_state": "A", "item": "예열 하한", "var_kind": "필수", "pqr_seq": new_pqr.pqr_seq}], session=s)
        assert [ws.code_name(c.var_kind, session=s) for c in s.scalars(select(WdWpsChange).where(WdWpsChange.wps_rev_seq == rev.wps_rev_seq))] == ["비필수", "필수"]
        upload(s, rev.attach_group_seq, "wd_wps_rev", rev.wps_rev_seq)
        ws.rev_submit(rev.wps_rev_seq, session=s)
        # 받침 PQR이 사라진(폐지된) 채로 승인하려는 경우: 승인이 막힌다
        change = s.scalars(select(WdWpsChange).where(WdWpsChange.item == "예열 하한")).one()
        change.pqr_seq = None
        with pytest.raises(Conflict) as e:
            ws.rev_approve(rev.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)
        assert "예열 하한" in e.value.message and st(s, rev) == "검토"
        change.pqr_seq = new_pqr.pqr_seq
        ws.rev_approve(rev.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)
        assert st(s, rev) == "유효"


def test_nonessential_change_without_pqr_is_ok(db, users):  # 04 7.1 필수 변수: 비필수 변경은 PQR 없이 승인한다
    with db() as s:
        _, rev = new_wps(s, users)
        fill(s, rev, make_pqr(s, "PQR-TN13"), users)
        ws.rev_save_children(rev, changes=[{"_state": "A", "item": "청소 방법", "var_kind": "비필수"}], session=s)
        upload(s, rev.attach_group_seq, "wd_wps_rev", rev.wps_rev_seq)
        ws.rev_submit(rev.wps_rev_seq, session=s)
        assert st(s, ws.rev_approve(rev.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)) == "유효"


def test_approve_blocked_when_pqr_abolished_meanwhile(db, users):  # 04 7.1 조합의 PQR: 검토 중에 받침 PQR이 폐지되면 승인할 수 없다
    with db() as s:
        _, rev = new_wps(s, users)
        pqr = make_pqr(s, "PQR-TN14")
        fill(s, rev, pqr, users)
        upload(s, rev.attach_group_seq, "wd_wps_rev", rev.wps_rev_seq)
        ws.rev_submit(rev.wps_rev_seq, session=s)
        ws.pqr_abolish(pqr.pqr_seq, P(users["qa"]), session=s)  # 검토 중인 개정은 폐지를 막는 대상(승인·유효)이 아니다
        with pytest.raises(Conflict):
            ws.rev_approve(rev.wps_rev_seq, P(users["qa2"]), today=TODAY, session=s)


def test_new_rev_copies_and_closes_previous(db, users):  # 04 7.1 시행: 새 개정이 유효가 되는 같은 트랜잭션에서 앞 유효 개정이 폐지(폐지일 = 시행일)
    with db() as s:
        h = make_wps(s, "WPS-TN15", rev_no="1", status="유효", written_by=users["edit"].user_seq)
        with as_user(users["edit"]):
            r2 = ws.rev_new(h.wps.wps_seq, session=s)
        assert r2.rev_no == "2" and st(s, r2) == "작성" and r2.processes == "GTAW"
        assert len(list(s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == r2.wps_rev_seq)))) == 1  # 조합·층 복사
        assert len(list(s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == r2.wps_rev_seq)))) == 3
        with pytest.raises(Conflict):  # 진행 중인 개정이 있으면 또 만들지 못한다
            ws.rev_new(h.wps.wps_seq, session=s)
        upload(s, r2.attach_group_seq, "wd_wps_rev", r2.wps_rev_seq)
        r2.effective_date = date(2027, 1, 10)
        ws.rev_submit(r2.wps_rev_seq, session=s)
        ws.rev_approve(r2.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)
        assert st(s, r2) == "유효" and st(s, h.rev) == "폐지" and h.rev.abolished_date == date(2027, 1, 10)
        assert s.get(WdWps, h.wps.wps_seq).current_rev_seq == r2.wps_rev_seq
        assert ws.wps_current_rev("WPS-TN15", session=s).rev_no == "2"


def test_future_effective_date_waits_for_daily(db, users):  # 04 7.1 시행·7.16: 시행일이 미래면 승인으로 두고 `WD.QUAL.DAILY` 첫 단계가 유효로
    with db() as s:
        h = make_wps(s, "WPS-TN16", rev_no="1", status="유효", written_by=users["edit"].user_seq)
        with as_user(users["edit"]):
            r2 = ws.rev_new(h.wps.wps_seq, session=s)
        upload(s, r2.attach_group_seq, "wd_wps_rev", r2.wps_rev_seq)
        r2.effective_date = TODAY + timedelta(days=5)
        ws.rev_submit(r2.wps_rev_seq, session=s)
        ws.rev_approve(r2.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)
        assert st(s, r2) == "승인" and st(s, h.rev) == "유효"
        assert ws.wps_effective_due(TODAY + timedelta(days=4), session=s) == []
        assert ws.wps_effective_due(TODAY + timedelta(days=5), session=s) == [r2.wps_rev_seq]
        assert st(s, r2) == "유효" and st(s, h.rev) == "폐지" and h.rev.abolished_date == TODAY + timedelta(days=5)
        assert ws.wps_effective_due(TODAY + timedelta(days=6), session=s) == []


def test_new_effective_rev_notifies_unstarted_joints(db, users):  # 04 7.1 알림: 옛 개정을 쓰는 미착수 이음이 있으면 `WD-WPS-REV`(용접관리, 그 작업반)
    with db() as s:
        h = make_wps(s, "WPS-TN17", rev_no="1", status="유효", written_by=users["edit"].user_seq)
        j = make_joint(s, h.rev, h.combos[0], "TN-CW-001")
        wo = s.get(WoWorkorder, j.wo_seq)
        crew = crew_of(s, "WC150-A")
        wo.crew_seq, wo.plant_seq, j.plant_seq = crew.crew_seq, crew.plant_seq, crew.plant_seq
        make_joint(s, h.rev, h.combos[0], "TN-CW-002", status="취부", wo=wo)  # 취부는 세지 않는다
        with as_user(users["edit"]):
            r2 = ws.rev_new(h.wps.wps_seq, session=s)
        upload(s, r2.attach_group_seq, "wd_wps_rev", r2.wps_rev_seq)
        ws.rev_submit(r2.wps_rev_seq, session=s)
        ws.rev_approve(r2.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "WD-WPS-REV")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert items and all("WPS-TN17 Rev.2" in i.message and "1개" in i.message for i in items)
        assert any(i.recipient_crew_seq == crew.crew_seq for i in items)
        assert {i.recipient_user_seq for i in items if i.recipient_user_seq} >= {users["edit"].user_seq, users["edit2"].user_seq}
        # 옛 개정을 쓰는 미착수 이음이 없으면 알림이 없다
        h2 = make_wps(s, "WPS-TN17B", rev_no="1", status="유효", written_by=users["edit"].user_seq)
        before = len(list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq))))
        with as_user(users["edit"]):
            r3 = ws.rev_new(h2.wps.wps_seq, session=s)
        upload(s, r3.attach_group_seq, "wd_wps_rev", r3.wps_rev_seq)
        ws.rev_submit(r3.wps_rev_seq, session=s)
        ws.rev_approve(r3.wps_rev_seq, P(users["qa"]), today=TODAY, session=s)
        assert len(list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))) == before


def test_effective_rev_cannot_be_edited(db, users):  # 04 5.9 규칙 ④: 유효 개정은 고칠 수 없다(고치려면 [새 개정])
    with db() as s:
        h = make_wps(s, "WPS-TN18", status="유효")
        with pytest.raises(Conflict):
            ws.rev_update(h.rev, {"joint_design": "다른 형상"}, session=s)
        with pytest.raises(Conflict):
            ws.rev_save_children(h.rev, layers=[{"_state": "A", "layer_kind": "가용접", "process": "GTAW"}], session=s)
        ws.rev_update(h.rev, {"joint_design": h.rev.joint_design, "positions": "1g,2g,5g,6g"}, session=s)  # 같은 값은 통과
        d = make_wps(s, "WPS-TN18D", status="작성")
        ws.rev_update(d.rev, {"joint_design": "다른 형상", "purge_required": True}, session=s)
        assert d.rev.joint_design == "다른 형상" and d.rev.purge_required


def test_abolish_rev(db, users):  # 04 5.9 [폐지]·7.1 이음의 개정: 유효 개정을 폐지하면 current가 비고, 작성 개정은 폐지가 아니라 삭제
    with db() as s:
        h = make_wps(s, "WPS-TN19", status="유효")
        with pytest.raises(Forbidden):
            ws.rev_abolish(h.rev.wps_rev_seq, P(users["edit"]), session=s)
        ws.rev_abolish(h.rev.wps_rev_seq, P(users["qa"]), session=s)
        assert st(s, h.rev) == "폐지" and h.rev.abolished_date == clock.today() and h.wps.current_rev_seq is None
        with pytest.raises(Conflict):
            ws.rev_abolish(h.rev.wps_rev_seq, P(users["qa"]), session=s)
        d = make_wps(s, "WPS-TN19D", status="작성")
        with pytest.raises(Conflict):
            ws.rev_abolish(d.rev.wps_rev_seq, P(users["qa"]), session=s)


def test_delete_rev_rules(db, users):  # 04 5.9 [삭제](작성 개정만). 이음이 가리키는 개정은 지우지 않는다. 마지막 개정이면 WPS도
    with db() as s:
        v = make_wps(s, "WPS-TN20", status="유효")
        with pytest.raises(Conflict):
            ws.rev_delete(v.rev.wps_rev_seq, session=s)
        d = make_wps(s, "WPS-TN20D", status="작성")
        make_joint(s, d.rev, d.combos[0], "TN-CW-020")
        with pytest.raises(Conflict) as e:
            ws.rev_delete(d.rev.wps_rev_seq, session=s)
        assert "이음" in e.value.message
        h = make_wps(s, "WPS-TN20H", rev_no="1", status="유효")
        r2 = make_wps(s, wps=h.wps, rev_no="2", status="작성", pqr=h.pqr)
        assert ws.rev_delete(r2.rev.wps_rev_seq, session=s) is False and s.get(WdWps, h.wps.wps_seq) is not None
        only = make_wps(s, "WPS-TN20O", status="작성")
        assert ws.rev_delete(only.rev.wps_rev_seq, session=s) is True and s.get(WdWps, only.wps.wps_seq) is None
        assert s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == only.rev.wps_rev_seq)).first() is None


def test_wps_update_header(db, users):  # 04 5.9 머리(WPS): 제목·사용·비고는 상태와 상관없이 고친다
    with db() as s:
        h = make_wps(s, "WPS-TN21", status="유효")
        ws.wps_update(h.wps, {"title": "새 제목", "use_yn": False, "remark": " 비고 "}, session=s)
        assert (h.wps.title, h.wps.use_yn, h.wps.remark) == ("새 제목", False, "비고")
        with pytest.raises(Invalid):
            ws.wps_update(h.wps, {"title": " "}, session=s)


def test_attach_api_guard_registered(db):  # 04 머리말: 첨부 API가 이 두 표의 비(非)작성 문서의 첨부 변경을 막는다
    from mes.modules.sy import attach_services as att

    assert "wd_wps_rev" in att.REV_TABLES and "wd_pqr" in att.REV_TABLES and "md_std_doc_rev" in att.REV_TABLES


# ---------------------------------------------------------------- 7.1 P번호·조합 찾기


def test_pno_of(db):  # 04 3.4·5.25 `pno_of`: 재질 글로 P번호 대응 한 줄. 사용 중지·없는 재질·빈 글은 None
    with db() as s:
        r = ws.pno_of("SA-516 Gr.70", session=s)
        assert (r["p_no"], r["group_no"], r["material"]) == ("1", "2", "SA-516 Gr.70") and r["spec_text"] and r["pno_seq"]
        assert ws.pno_of("SA-213 T22", session=s)["p_no"] == "5A" and ws.pno_of(" SA-105 ", session=s)["p_no"] == "1"
        assert ws.pno_of("없는 재질", session=s) is None and ws.pno_of("", session=s) is None and ws.pno_of(None, session=s) is None
        s.scalars(select(WdPnoMap).where(WdPnoMap.material == "SA-105")).one().use_yn = False
        s.flush()
        assert ws.pno_of("SA-105", session=s) is None


def test_combo_match(db):  # 04 7.1 `wps_combo_match`: 번호 순서로 처음 맞는 것. P번호 없으면 하나뿐일 때만
    with db() as s:
        h = make_wps(s, "WPS-TM1", combos=[dict(p_no_a="1", p_no_b="1", thk_min_mm=Decimal("3"), thk_max_mm=Decimal("10")),
                                           dict(p_no_a="1", p_no_b="5A", thk_min_mm=Decimal("3"), thk_max_mm=Decimal("10")),
                                           dict(p_no_a="1", p_no_b="1", thk_min_mm=Decimal("8"), thk_max_mm=Decimal("30"), od_min_mm=Decimal("50"))])
        r = h.rev.wps_rev_seq
        m = lambda *a, **k: ws.wps_combo_match(r, *a, session=s, **k)  # noqa: E731
        assert m("1", "1", "5").combo_no == 1 and m("5A", "1", 5).combo_no == 2  # 짝은 순서를 가리지 않는다
        assert m("1", "1", "9", "60").combo_no == 1  # 번호 순서로 처음 맞는 것
        assert m("1", "1", 20, 60).combo_no == 3 and m("1", "1", 20, 40) is None  # 외경 하한 밖
        assert m("1", "1", 2) is None and m("1", "1", 31) is None and m("2", "2", 5) is None
        assert m(None, None, 20, 60).combo_no == 3  # P번호 미정: 두께·외경에 맞는 조합이 하나뿐
        assert m(None, None, 5) is None  # 여럿이면 사람이 고른다
        assert [c.combo_no for c in ws.wps_combo_candidates(r, None, None, 5, session=s)] == [1, 2]


# ---------------------------------------------------------------- 7.2 WPS 대조


@pytest.fixture()
def rev2(db):
    """GTAW 루트·필러(재료 분류 ER70S-2)·SMAW 캡(E7018) 층 + 조합 둘. 자세 1G,2G,5G,6G."""
    with db() as s:
        h = make_wps(s, "WPS-TW1", processes=("GTAW", "SMAW"), layers=[("루트", "GTAW"), ("필러", "GTAW", "ER70S-2"), ("캡", "SMAW", "E7018")],
                     combos=[dict(p_no_a="1", p_no_b="1", thk_min_mm=Decimal("3"), thk_max_mm=Decimal("10"), od_min_mm=Decimal("50"),
                                  preheat_min_c=10, interpass_max_c=250),
                             dict(p_no_a="1", p_no_b="5A", thk_min_mm=Decimal("5"), thk_max_mm=Decimal("20"), preheat_min_c=100,
                                  interpass_max_c=200, filler_class="ER90S-B3")], purge_required=True)
        return {"rev": h.rev.wps_rev_seq, "c1": h.combos[0].combo_seq, "c2": h.combos[1].combo_seq, "wps": h.wps.wps_seq}


def match(db, rev, cond):
    with db() as s:
        return ws.wps_match(rev, cond, session=s)


def codes_of(r):
    return [f["code"] for f in r["fails"]]


def test_match_ok_returns_combo(db, rev2):  # 04 7.2: 맞으면 ok와 고른 조합
    r = match(db, rev2["rev"], {"base_a_p_no": "1", "base_b_p_no": "1", "thk_mm": Decimal("8"), "od_mm": Decimal("60"), "weld_position": "5G"})
    assert r["ok"] and r["fails"] == [] and r["combo_seq"] == rev2["c1"] and r["combo_no"] == 1 and r["candidates"] == [rev2["c1"]]
    assert match(db, rev2["rev"], {})["ok"]  # 아무 조건도 없으면 대조할 것이 없다


def test_match_revision_state(db, rev2):  # 04 7.2 개정: 이음의 WPS 개정이 `유효`여야 한다(`check_effective`)
    assert match(db, rev2["rev"], {"check_effective": True})["ok"]
    with db() as s:
        s.get(WdWpsRev, rev2["rev"]).status = code("1510", "폐지", session=s)
    r = match(db, rev2["rev"], {"check_effective": True})
    assert codes_of(r) == ["WD_WPS_NOT_EFFECTIVE"] and "폐지" in r["fails"][0]["message"] and r["fails"][0]["field"] == "wps_rev_seq"
    assert match(db, rev2["rev"], {})["ok"]  # check_effective가 없으면 상태를 보지 않는다(일람표 저장)
    nf = match(db, 999999, {"thk_mm": 1})
    assert not nf["ok"] and codes_of(nf) == ["WD_WPS_NOT_FOUND"]


def test_match_pno_pair(db, rev2):  # 04 7.2 P번호 짝: 모재 A·B의 P번호 짝이 조합 안(순서 무관)
    rev = rev2["rev"]
    assert match(db, rev, {"base_a_p_no": "5a", "base_b_p_no": "1", "thk_mm": 10})["combo_seq"] == rev2["c2"]  # 순서·대소문자 무관
    r = match(db, rev, {"base_a_p_no": "8", "base_b_p_no": "1"})
    assert codes_of(r) == ["WD_WPS_PNO"] and r["fails"][0]["field"] == "base_a_p_no" and "8" in r["fails"][0]["message"]
    assert match(db, rev, {"base_a_p_no": "5A", "base_b_p_no": "5A"})["fails"][0]["code"] == "WD_WPS_PNO"  # 5A-5A 짝은 없다
    assert match(db, rev, {"base_a_p_no": "5A"})["ok"]  # 한쪽만 알면 그 P번호가 어느 조합에든 있으면
    assert codes_of(match(db, rev, {"base_b_p_no": "9"})) == ["WD_WPS_PNO"]
    assert match(db, rev, {"base_a_p_no": None, "base_b_p_no": None})["ok"]  # 모재 미정이면 대조하지 않는다


def test_match_thickness_and_od(db, rev2):  # 04 7.2 두께·외경: 이음 두께·외경이 조합 범위 안
    rev, pair = rev2["rev"], {"base_a_p_no": "1", "base_b_p_no": "1"}
    assert match(db, rev, {**pair, "thk_mm": 3, "od_mm": 50})["ok"] and match(db, rev, {**pair, "thk_mm": 10})["ok"]  # 경계 포함
    lo = match(db, rev, {**pair, "thk_mm": Decimal("2.99")})
    hi = match(db, rev, {**pair, "thk_mm": Decimal("10.01")})
    assert codes_of(lo) == codes_of(hi) == ["WD_WPS_THK"] and lo["fails"][0]["field"] == "thk_mm"
    od = match(db, rev, {**pair, "thk_mm": 8, "od_mm": Decimal("49.99")})
    assert codes_of(od) == ["WD_WPS_THK"] and od["fails"][0]["field"] == "od_mm"
    assert match(db, rev, {**pair, "thk_mm": 8, "od_mm": None})["ok"]  # 판재(외경 없음)는 외경 하한을 보지 않는다
    assert match(db, rev, {"thk_mm": 25})["fails"][0]["code"] == "WD_WPS_THK"  # P번호 없이 두께만: 어느 조합에도 안 맞음
    assert match(db, rev, {"thk_mm": 15})["ok"]  # 조합 2(5~20)에 맞는다


def test_match_given_combo(db, rev2):  # 04 7.2 `combo_seq`: 정해진 조합 하나만 본다
    rev = rev2["rev"]
    assert match(db, rev, {"combo_seq": rev2["c2"], "base_a_p_no": "1", "base_b_p_no": "5A", "thk_mm": 15})["ok"]
    r = match(db, rev, {"combo_seq": rev2["c1"], "base_a_p_no": "1", "base_b_p_no": "5A", "thk_mm": 15})
    assert codes_of(r) == ["WD_WPS_PNO"]
    other = match(db, rev, {"combo_seq": 999999})
    assert codes_of(other) == ["WD_WPS_COMBO"]


def test_match_position(db, rev2):  # 04 7.2 자세: 이음 자세와 패스 자세가 개정의 positions 안
    rev = rev2["rev"]
    assert match(db, rev, {"weld_position": "5g", "position": "6G"})["ok"]
    r = match(db, rev, {"weld_position": "3G", "position": "4G"})
    assert codes_of(r) == ["WD_WPS_POSITION", "WD_WPS_POSITION"] and [f["field"] for f in r["fails"]] == ["weld_position", "position"]
    assert match(db, rev, {"weld_position": ""})["ok"]


def test_match_layer_and_process(db, rev2):  # 04 7.2 층·프로세스: 패스의 층이 개정의 층에 있고, 프로세스는 그 층의 값
    rev = rev2["rev"]
    assert match(db, rev, {"layer_kind": "루트", "process": "GTAW"})["ok"]
    assert match(db, rev, {"layer_kind": "캡", "process": "SMAW"})["ok"]  # 이름으로
    gone = match(db, rev, {"layer_kind": "이면", "process": "GTAW"})
    assert codes_of(gone) == ["WD_WPS_LAYER"] and gone["fails"][0]["field"] == "layer_kind"
    wrong = match(db, rev, {"layer_kind": "캡", "process": "GTAW"})
    assert codes_of(wrong) == ["WD_WPS_LAYER"] and wrong["fails"][0]["field"] == "process"
    assert match(db, rev, {"process": "SMAW"})["ok"] and codes_of(match(db, rev, {"process": "SAW"})) == ["WD_WPS_LAYER"]
    with db() as s:
        gt = code("4501", "GTAW", session=s)
        cap = code("4505", "캡", session=s)
    assert match(db, rev, {"layer_kind": cap, "process": gt})["fails"][0]["field"] == "process"  # 코드값으로도


def test_match_filler_class(db, rev2):  # 04 7.2 재료 분류: 층의 filler_class(비면 조합의 값)와 같아야 한다
    rev, c1 = rev2["rev"], rev2["c1"]
    assert match(db, rev, {"combo_seq": c1, "layer_kind": "루트", "filler_class": "er70s-2"})["ok"]  # 층 값이 없으면 조합의 값, 대소문자 무시
    assert match(db, rev, {"combo_seq": c1, "layer_kind": "캡", "filler_class": "E7018"})["ok"]  # 층의 값
    bad = match(db, rev, {"combo_seq": c1, "layer_kind": "캡", "filler_class": "E6010"})
    assert codes_of(bad) == ["WD_WPS_FILLER"] and "E7018" in bad["fails"][0]["message"]
    assert codes_of(match(db, rev, {"combo_seq": c1, "layer_kind": "필러", "filler_class": "ER90S-B3"})) == ["WD_WPS_FILLER"]
    assert codes_of(match(db, rev, {"combo_seq": rev2["c2"], "layer_kind": "루트", "filler_class": "ER70S-2"})) == ["WD_WPS_FILLER"]  # 조합 2는 ER90S-B3
    assert match(db, rev, {"filler_class": "아무거나"})["ok"]  # 조합·층을 정하지 못하면 건너뛴다


def test_match_preheat_interpass(db, rev2):  # 04 7.2 예열·층간: 측정값 ≥ 최소, ≤ 최대, 필수인데 없으면 MISSING
    rev, c2 = rev2["rev"], rev2["c2"]
    base = {"combo_seq": c2}
    assert match(db, rev, {**base, "preheat_c": 100, "interpass_c": 200})["ok"]  # 경계 포함
    low = match(db, rev, {**base, "preheat_c": 99})
    high = match(db, rev, {**base, "interpass_c": 201})
    assert codes_of(low) == ["WD_PREHEAT_LOW"] and "100" in low["fails"][0]["message"]
    assert codes_of(high) == ["WD_INTERPASS_HIGH"] and high["fails"][0]["field"] == "interpass_c"
    miss = match(db, rev, {**base, "preheat_required": True, "interpass_required": True})
    assert codes_of(miss) == ["WD_PREHEAT_MISSING", "WD_INTERPASS_MISSING"]
    assert match(db, rev, {**base, "preheat_c": None, "interpass_c": None})["ok"]  # 필수가 아니면 비어도 된다
    assert match(db, rev, {"preheat_c": 1})["ok"]  # 조합을 정하지 못하면 비교하지 않는다


def test_match_purge(db, rev2):  # 04 7.2 퍼지: 개정의 purge_required면 합격 취부의 purge_ok. 키가 있을 때만 본다
    rev = rev2["rev"]
    assert codes_of(match(db, rev, {"purge_ok": False})) == ["WD_PURGE_NOT_READY"] and codes_of(match(db, rev, {"purge_ok": None})) == ["WD_PURGE_NOT_READY"]
    assert match(db, rev, {"purge_ok": True})["ok"] and match(db, rev, {})["ok"]
    with db() as s:
        s.get(WdWpsRev, rev).purge_required = False
    assert match(db, rev, {"purge_ok": False})["ok"]  # 퍼지를 요구하지 않는 WPS


def test_match_collects_all_fails_in_table_order(db, rev2):  # 04 7.2: 표의 순서로 모두 돌려준다(패스 시작은 첫 번째로 막는다)
    with db() as s:
        s.get(WdWpsRev, rev2["rev"]).status = code("1510", "폐지", session=s)
    r = match(db, rev2["rev"], {"check_effective": True, "base_a_p_no": "8", "base_b_p_no": "8", "weld_position": "3G", "layer_kind": "이면",
                                "purge_ok": False})
    assert codes_of(r) == ["WD_WPS_NOT_EFFECTIVE", "WD_WPS_PNO", "WD_WPS_POSITION", "WD_WPS_LAYER", "WD_PURGE_NOT_READY"]
    assert not r["ok"] and all(f["message"] for f in r["fails"])


def test_match_rev_without_combos(db):  # 04 7.2: 조합이 없는 개정은 P번호·두께를 맞출 수 없다
    with db() as s:
        h = make_wps(s, "WPS-TW2", status="작성")
        for c in h.combos:
            s.delete(c)
        s.flush()
        r = ws.wps_match(h.rev.wps_rev_seq, {"base_a_p_no": "1", "base_b_p_no": "1", "thk_mm": 5}, session=s)
        assert codes_of(r) == ["WD_WPS_PNO", "WD_WPS_THK"] and r["combo_seq"] is None


def test_match_is_pure(db, rev2):  # 04 7.2 순수 판정: 부르기 전후 DB가 같다
    with db() as s:
        before = s.execute(select(WdWpsRev.status, WdWpsRev.positions)).all()
        ws.wps_match(rev2["rev"], {"base_a_p_no": "1", "base_b_p_no": "1", "thk_mm": 5, "layer_kind": "루트"}, session=s)
        s.rollback()
        assert s.execute(select(WdWpsRev.status, WdWpsRev.positions)).all() == before
