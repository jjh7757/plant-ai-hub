"""기록 정정(04 7.15절, 5.20절 규칙): 패스 정정·취소, 취부·완료 정정, `wd_weld_edit`·`wd_joint_hist`, POP 같은 근무일 정정."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.wd import services as wd
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdJoint, WdWeld, WdWeldEdit, WdWeldPass, WdWelderLog

from ..pp.helpers import at, freeze
from .helpers import actor, fake_inputs, fitup_body, insp_item_seq, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


@pytest.fixture()
def sc(db, pop_worker, weld_env, monkeypatch):
    s = weld_scene(db, pop_worker, "E1", n_joints=2)
    s.result = start_weld_result(db, s)
    fake_inputs(monkeypatch)
    a = actor(s)
    with db() as x:
        s.fitup = ws.fitup_save(s.wo, s.joints[0], fitup_body(s), a, session=x)["fitup_seq"]
        p = ws.pass_start(s.wo, s.joints[0], pass_body(s), a, session=x)
        ws.pass_end(p["pass_seq"], a, session=x)
        q = ws.pass_start(s.wo, s.joints[0], pass_body(s, layer="캡"), a, session=x)
        ws.pass_end(q["pass_seq"], a, session=x)
        s.p1, s.p2, s.weld = p["pass_seq"], q["pass_seq"], p["weld_seq"]
        ws.weld_complete(s.weld, s.wo, {"vt_judge": "합격"}, a, session=x)
    return s


def admin_actor():
    return ws.Actor(worker_seq=None, src="관리화면")


def test_pass_edit_fields_and_log(db, sc):  # 7.15: 측정값·메모 정정 → wd_weld_edit(이전→이후, 사유)·wd_joint_hist(정정)
    with db() as s:
        r = ws.pass_edit(sc.p1, {"preheat_c": 25, "amp": "110", "note": "측정 다시"}, "측정값 잘못 넣음", admin_actor(), session=s)
        assert {c["item"] for c in r["changes"]} == {"preheat_c", "amp", "note"}
        p = s.get(WdWeldPass, sc.p1)
        assert p.preheat_c == 25 and str(p.amp) == "110.0"
        e = s.scalars(select(WdWeldEdit).where(WdWeldEdit.row_seq == sc.p1, WdWeldEdit.table_name == "wd_weld_pass")).one()
        assert e.action == "정정" and e.reason == "측정값 잘못 넣음" and any(c["item"] == "preheat_c" for c in json.loads(e.changes))


def test_pass_edit_rejects(db, sc):  # 7.15: 고칠 수 없는 칸, 사유★, 대조 다시(예열), 시각은 실적 안
    with db() as s:
        with pytest.raises(Invalid) as e:
            ws.pass_edit(sc.p1, {"welder_seq": 1}, "x", admin_actor(), session=s)
        assert e.value.code == "not_editable"
        with pytest.raises(Invalid) as e:
            ws.pass_edit(sc.p1, {"preheat_c": 30}, "", admin_actor(), session=s)
        assert e.value.code == "need_reason"
        with pytest.raises(Conflict) as e:
            ws.pass_edit(sc.p1, {"preheat_c": 5}, "x", admin_actor(), session=s)
        assert e.value.code == "WD_PREHEAT_LOW"
        with pytest.raises(Invalid) as e:
            ws.pass_edit(sc.p1, {"start_at": "2027-01-19T06:00"}, "x", admin_actor(), session=s)
        assert e.value.code == "time_invalid"


def _extra_issue(db, sc, *, issued="2027-01-19T07:00"):
    """같은 용접사에게 불출되는 두 번째 Lot(다른 식별표, 작업지시의 프로젝트·호기)."""
    from mes.modules.wd import cons_services as cs
    from mes.modules.wo.models import WoWorkorder

    from . import cons_helpers as ch

    with db() as s:
        wo = s.get(WoWorkorder, sc.wo)
        tag = ch.make_tag(s, ch.ITEM, qty="5", pjt=wo.pjt_no, unit=wo.unit_no, plant_seq=wo.plant_seq)
        iss = cs.cons_issue(tag.tag_seq, sc.worker, sc.wo, "1", by_worker=sc.worker, now=datetime.fromisoformat(issued), session=s)
        return iss.issue_seq, tag.tag_seq


def test_pass_edit_lot_change_uses_pass_check(db, sc):  # 7.15·7.7: 정정으로 Lot을 바꿔도 패스 시작과 같은 대조(상태·그 시각 불출·노출·프로젝트·분류), 이력에 tag_seq
    from mes.modules.wd.models import WdConsIssue

    ok_iss, ok_tag = _extra_issue(db, sc)
    with db() as s:
        r = ws.pass_edit(sc.p1, {"cons_issue_seq": ok_iss}, "Lot 잘못 고름", admin_actor(), session=s)
        assert {c["item"] for c in r["changes"]} == {"cons_issue_seq", "tag_seq"}
        assert [c["after"] for c in r["changes"] if c["item"] == "tag_seq"] == [ok_tag] and s.get(WdWeldPass, sc.p1).tag_seq == ok_tag
    bad_pjt, _t = _extra_issue(db, sc)
    late, _t = _extra_issue(db, sc, issued="2027-01-19T20:00")  # 그 패스 시각에는 아직 불출되지 않았다
    exposed, _t = _extra_issue(db, sc)
    returned, _t = _extra_issue(db, sc)
    with db() as s:
        s.get(WdConsIssue, bad_pjt).pjt_no = "OTHER-PJT"  # 불출 뒤 프로젝트가 다르게 적힌 경우
        s.get(WdConsIssue, exposed).limit_at = datetime(2027, 1, 19, 7, 30)  # 패스 전에 한도 지남
        x = s.get(WdConsIssue, returned)
        x.status, x.returned_at = code_of("4512", "반납", s), datetime(2027, 1, 19, 7, 45)  # 패스 전에 반납
    for iss, c in ((bad_pjt, "WD_CONS_PROJECT"), (late, "WD_CONS_NOT_ISSUED"), (exposed, "WD_CONS_EXPOSED"), (returned, "WD_CONS_NOT_ISSUED")):
        with db() as s, pytest.raises(Conflict) as e:
            ws.pass_edit(sc.p1, {"cons_issue_seq": iss}, "x", admin_actor(), session=s)
        assert e.value.code == c, (iss, e.value.code)
    with db() as s:  # 그 패스 때는 불출 중이었다가 지금은 반납된 것은 맞다
        x = s.get(WdConsIssue, returned)
        x.returned_at = datetime(2027, 1, 19, 23, 0)
    with db() as s:
        assert ws.pass_edit(sc.p1, {"cons_issue_seq": returned}, "반납 전 Lot", admin_actor(), session=s)["changes"]


def code_of(major, name, s):
    from plant_common.codes import code

    return code(major, name, session=s)


def test_pass_edit_cannot_null_required(db, sc):  # 7.9 13·7.15: 그 층에 필수인 예열·층간·시각·Lot은 정정으로 지울 수 없다
    with db() as s, pytest.raises(Conflict) as e:
        ws.pass_edit(sc.p1, {"preheat_c": None}, "x", admin_actor(), session=s)  # 루트
    assert e.value.code == "WD_PREHEAT_MISSING"
    with db() as s, pytest.raises(Conflict) as e:
        ws.pass_edit(sc.p2, {"interpass_c": None}, "x", admin_actor(), session=s)  # 캡
    assert e.value.code == "WD_INTERPASS_MISSING"
    for k in ("end_at", "start_at", "cons_issue_seq"):
        with db() as s, pytest.raises(Invalid) as e:
            ws.pass_edit(sc.p1, {k: None}, "x", admin_actor(), session=s)
        assert e.value.code == "need_value"
    from ..pp.helpers import set_env  # 필수가 아니게 설정하면 지울 수 있다(패스 시작과 같은 판정)

    set_env(db, "wd.preheat_required", "0")
    with db() as s:
        assert ws.pass_edit(sc.p1, {"preheat_c": None}, "설정 해제", admin_actor(), session=s)["changes"][0]["after"] is None


def test_pop_edit_body_filtered(db, sc, pop_login):  # 7.15·5.20: POP 정정 주소는 고칠 수 있는 칸만 받는다(그 밖의 키는 버린다), 고칠 수 없는 칸은 422
    c = pop_login(sc.emp)
    B = "/api/v1/pop/wd"
    r = c.post(f"{B}/passes/{sc.p1}/edit", json={"reason": "x", "note": "메모", "status": "취소", "wpq_seq": 1, "recorded_by": 1})
    assert r.status_code == 200, r.text
    assert [x["item"] for x in r.json()["changes"]] == ["note"]
    with db() as s:
        assert code_name(s.get(WdWeldPass, sc.p1).status) == "완료"
    r = c.post(f"{B}/passes/{sc.p1}/edit", json={"reason": "x", "welder_seq": 1})
    assert r.status_code == 422 and r.json()["code"] == "not_editable"


def test_pop_edit_guard(db, sc, pop_worker):  # 7.15 POP: 기록한 사람이나 반장, 같은 근무일
    other = pop_worker("TWE-OTH", groups=("WORKER",))
    with db() as s:
        with pytest.raises(Forbidden):
            ws.pass_edit(sc.p1, {"preheat_c": 25}, "x", actor(sc, other), pop=True, session=s)
        ws.pass_edit(sc.p1, {"preheat_c": 26}, "x", actor(sc), pop=True, session=s)
    freeze(datetime(2027, 1, 20, 9, 0))
    with db() as s:
        with pytest.raises(Conflict) as e:
            ws.pass_edit(sc.p1, {"preheat_c": 27}, "x", actor(sc), pop=True, session=s)
        assert e.value.code == "time_over"


def test_cancel_after_complete_reverts(db, sc):  # 7.15 패스 취소: 완료 뒤 취소는 용접 기록 진행·이음 상태 다시 계산, 연속성 다시
    with db() as s:
        r = ws.pass_cancel_admin(sc.p2, "용접사 잘못 넣음", admin_actor(), session=s)
        assert r["status_name"] == "취소" and r["joint_status_name"] == "취부"
        assert code_name(s.get(WdWeld, sc.weld).status) == "진행" and s.get(WdJoint, sc.joints[0]).welded_at is None
        lg = s.scalars(select(WdWelderLog).where(WdWelderLog.welder_seq == sc.welder_seq, WdWelderLog.used_date == date(2027, 1, 19))).one()
        assert lg.pass_count == 1


def test_cancel_blocked_after_judged(db, sc):  # 7.15·5.20 ③ 검사가 판정된 이음의 패스는 정정만, 취소는 막음
    with db() as s:
        wd.joint_set_inspected(sc.joints[0], {"insp_seq": 1, "insp_no": "QI-T-E1", "insp_item_seq": insp_item_seq(s, "RT")}, "합격", session=s)
        with pytest.raises(Conflict) as e:
            ws.pass_cancel_admin(sc.p1, "x", admin_actor(), session=s)
        assert e.value.code == "insp_judged"
        ws.pass_edit(sc.p1, {"note": "판정 뒤 메모"}, "x", admin_actor(), session=s)
        with pytest.raises(Conflict):
            ws.weld_edit(sc.weld, {"vt_judge": "불합격"}, "x", admin_actor(), session=s)
        ws.weld_edit(sc.weld, {"vt_note": "메모만"}, "x", admin_actor(), session=s)


def test_weld_and_fitup_edit_recalc(db, sc):  # 7.15 취부·완료: 육안 판정을 바꾸면 이음 상태 다시 계산, 패스 있는 이음의 취부 판정은 못 바꿈
    with db() as s:
        r = ws.weld_edit(sc.weld, {"vt_judge": "불합격"}, "육안 재판정", admin_actor(), session=s)
        assert r["joint_status_name"] == "취부"
        r = ws.weld_edit(sc.weld, {"vt_judge": "합격"}, "다시 합격", admin_actor(), session=s)
        assert r["joint_status_name"] == "검사대기"
        with pytest.raises(Conflict) as e:
            ws.fitup_edit(sc.fitup, {"judge": "불합격"}, "x", admin_actor(), session=s)
        assert e.value.code == "has_passes"
        r = ws.fitup_edit(sc.fitup, {"gap_mm": "2.0", "note": "다시 잼"}, "x", admin_actor(), session=s)
        assert {c["item"] for c in r["changes"]} == {"gap_mm", "note"}
        with pytest.raises(Invalid):
            ws.fitup_edit(sc.fitup, {"joint_seq": 1}, "x", admin_actor(), session=s)


def test_fitup_judge_change_without_passes(db, sc):  # 7.15: 패스 없는 이음의 취부 판정 정정 → 미착수
    with db() as s:
        f = ws.fitup_save(sc.wo, sc.joints[1], fitup_body(sc, 1), actor(sc), session=s)
        r = ws.fitup_edit(f["fitup_seq"], {"judge": "불합격"}, "판정 잘못", admin_actor(), session=s)
        assert r["joint_status_name"] == "미착수"
