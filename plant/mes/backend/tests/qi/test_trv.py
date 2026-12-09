"""05 7.17절 공정 이동표 (5.11절): 단계 × 활동, 기록에서 끄는 서명 칸, 손 서명·대리 서명(기록이 없는 칸만), [이동표 확인] 조건과 출력본, 확인 풀기, `trv_get`."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid

from mes.modules.qi import point_services as ps
from mes.modules.qi import services as qi
from mes.modules.qi import trv_services as tv
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiTrv, QiTrvSign

from .helpers import act, act_of, flow_acts, make_attach, make_flow_itp, make_flow_plan, make_insp, make_witness, nt_count, run_of


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _acts(s):
    rows = flow_acts(s, a10=("이음 단위", "R", None, None), a20=("이음 단위", "H", "R", None), a30=("없음", "R", "W", None), a40=None)
    rows.append(act(s, 90, "서류 최종 검토", "서류검토", proc=None, self_="R", ai="R"))
    return rows


def test_grid_rows_and_record_signs(db, make_user):  # 7.17 단계·검사원 서명(자체 기록의 확정자·확정일)
    u = make_user("tqtrv01", ["QAMGR"])
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0001")
        itp = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT1")
        a20 = act_of(s, itp, 20)
        i = make_insp(s, wos["P50"], a20, no="QI-T-QT01", confirmed_by=u.user_seq)
        i.confirmed_at = datetime(2027, 1, 16, 17, 12)
        ps.point_complete(run_seq=run_of(s, itp, 20, "자체", wos["P50"]).run_seq, insp_seq=i.insp_seq, session=s)
        g = tv.trv_grid(itp.itp_seq, session=s)
        assert [(r["erp_wo_no"], r["act_no"]) for r in g["rows"]] == [(wos["P50"].erp_wo_no, 10), (wos["P50"].erp_wo_no, 20),
                                                                     (wos["P70"].erp_wo_no, 30), (None, 90)]
        r20 = g["rows"][1]
        assert r20["sign_inspector"]["date"] == date(2027, 1, 16) and r20["sign_inspector"]["kind"] == "기록" and r20["pt_self_insp_no"] == "QI-T-QT01"
        assert r20["sign_worker"] is None  # 공정완료 실적이 없다
        assert g["head"]["itp_no"] == itp.itp_no and g["head"]["trv_status"] == "진행"


def test_signs_only_where_no_record(db):  # 7.17 손 서명: 기록이 없는 칸만, 작업자 칸 없음, 대리 서명은 입회자·서명본★. 공정에 매지 않은 활동은 서명이 완료
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0002")
        itp = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT2")
        a20, a90 = act_of(s, itp, 20), act_of(s, itp, 90)
        with pytest.raises(Conflict) as e:
            tv.trv_sign(itp.itp_seq, a20.act_seq, wos["P50"].wo_seq, "작업자", session=s)
        assert e.value.code == "auto_only"
        tv.trv_sign(itp.itp_seq, a90.act_seq, None, "검사원", actor=Actor(worker_seq=None), sign_date=date(2027, 1, 18), session=s)
        assert run_of(s, itp, 90, "자체").status == code("5505", "완료", session=s)
        with pytest.raises(Conflict):
            tv.trv_sign(itp.itp_seq, a90.act_seq, None, "검사원", session=s)
        with pytest.raises(Invalid) as e:
            tv.trv_sign(itp.itp_seq, a90.act_seq, None, "공인검사원", witness_seq=make_witness(s, "T이동공인"), sign_date="2027-01-18", session=s)
        assert e.value.code == "need_signed_copy"
        g = tv.trv_sign(itp.itp_seq, a90.act_seq, None, "공인검사원", witness_seq=make_witness(s, "T이동공인2"), sign_date="2027-01-18",
                        attach_group_seq=make_attach(s, "qi_trv_sign"), session=s)
        assert g["sign_method"] == "대리" and s.get(QiTrvSign, g["sign_seq"]).attach_group_seq
        with pytest.raises(Conflict) as e:
            tv.trv_sign(itp.itp_seq, a20.act_seq, wos["P50"].wo_seq, "발주처", witness_seq=make_witness(s, "T발주X", "발주처"),
                        attach_group_seq=make_attach(s, "qi_trv_sign"), session=s)
        assert e.value.code == "no_point"


def test_confirm_conditions_and_output(db):  # 5.11 규칙 ②·③: H 완료·미결 부적합 0·모든 작업지시 공정완료 → 확인, PDF를 01 첨부에
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0003")
        itp = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT3")
        with pytest.raises(Conflict) as e:
            tv.trv_confirm(itp.itp_seq, session=s)
        assert e.value.code == "trv_not_ready" and any("H 포인트" in x for x in e.value.extra["reasons"])
        ps.point_complete(run_seq=run_of(s, itp, 20, "자체", wos["P50"]).run_seq, basis="끝", session=s)
        with pytest.raises(Conflict) as e:
            tv.trv_confirm(itp.itp_seq, session=s)
        assert any("공정완료 전" in x for x in e.value.extra["reasons"])
        for w in wos.values():
            w.status = code("2501", "공정완료", session=s)
        s.flush()
        t = tv.trv_confirm(itp.itp_seq, actor=Actor(user_seq=None), session=s)
        assert t["trv_status"] == "확인완료" and t["print_attach_group_seq"] and t["print_rev"] == 0
        from mes.modules.sy.attach_services import attach_list

        files = attach_list(t["print_attach_group_seq"], session=s)
        assert files and files[0]["file_name"].startswith(f"공정이동표-{itp.itp_no}")
        got = qi.trv_get(plan.plan_seq, session=s)
        assert got["trv_status"] == "확인완료" and got["print_attach_group_seq"] == t["print_attach_group_seq"]
        with pytest.raises(Conflict):
            tv.trv_confirm(itp.itp_seq, session=s)
        tv.trv_unconfirm(itp.itp_seq, session=s)
        assert s.get(QiTrv, itp.itp_seq).trv_status == "진행"


def test_reopen_for_corrected_record(db):  # 7.17 끝: 확인 뒤 기록이 정정되면 확인완료를 풀고 QI-TRV-REOPEN
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0004")
        itp = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT4")
        i = make_insp(s, wos["P50"], act_of(s, itp, 20), no="QI-T-QT04")
        s.get(QiTrv, itp.itp_seq).trv_status = "확인완료"
        before = nt_count(s, "QI-TRV-REOPEN")
        assert tv.trv_reopen_for_insp(i.insp_seq, session=s) is True
        assert s.get(QiTrv, itp.itp_seq).trv_status == "진행" and nt_count(s, "QI-TRV-REOPEN") > before
        assert tv.trv_reopen_for_insp(i.insp_seq, session=s) is False


def test_trv_get_missing_sign_cells(db):  # 9.4 trv_get: missing = 끝나지 않은 실행 행 + 서명 칸(작업자 칸 등), 원소마다 sign_col
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0005")
        itp = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT5")
        got = qi.trv_get(plan.plan_seq, session=s)
        cols = {(m["act_no"], m["sign_col"]) for m in got["missing"]}
        assert (10, "작업자") in cols and (20, "검사원") in cols and (30, "공인검사원") in cols and (90, "검사원") in cols
        assert all("sign_col" in m for m in got["missing"])
        assert got["itp_no"] == itp.itp_no and got["rev"] == 0


def test_print_api(admin, db):  # 5.11 [출력]: GET /api/v1/mes/qi/travelers/{itp}/print → PDF, 사용 기록
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0006")
        itp_seq = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT6").itp_seq
    r = admin.get(f"/api/v1/mes/qi/travelers/{itp_seq}/print")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
    assert admin.get("/api/v1/mes/qi/travelers/999999/print").status_code == 404


def test_print_and_screen_blocked_over_grade_ceiling(admin, db, make_user, login_as):  # 7.1·8.3: ITP 등급이 열람 상한을 넘으면 출력·조회·처리 403
    from mes.modules.sy.seed.s120_groups import add_data_auth

    from ..md.helpers import grant_plants

    with db() as s:
        plan, wos = make_flow_plan(s, "T-QT-0099")
        plan.sec_grade = code("1511", "대외비", session=s)
        itp = make_flow_itp(s, plan, _acts(s), tpl_cd="TT-QT99")
        itp_seq, plant = itp.itp_seq, plan.plant_seq
    u = make_user("tqt99", ["QAMGR"])
    grant_plants(db, u.worker_seq, rw=[plant])
    with db() as s:
        add_data_auth(s, "등급", worker_seq=u.worker_seq, max_grade="사내")
    u2 = make_user("tqt98", ["QAMGR"])  # 상한이 기본(내부 = 대외비)인 같은 그룹은 열 수 있다 — 403이 권한 때문이 아님을 가른다
    grant_plants(db, u2.worker_seq, rw=[plant])
    assert login_as("tqt98").get(f"/api/v1/mes/qi/travelers/{itp_seq}/print").status_code == 200
    c = login_as("tqt99")
    assert c.get(f"/api/v1/mes/qi/travelers/{itp_seq}/print").status_code == 403
    P = "/api/v1/mes/qi/05-03"
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": plant, "erp_plan_no": "T-QT-0099"}}).status_code == 403
    assert c.post(f"{P}/actions/print", json={"key": {"itp_seq": itp_seq}}).status_code == 403
    assert c.post(f"{P}/actions/confirm", json={"key": {"itp_seq": itp_seq}}).status_code == 403
    assert admin.get(f"/api/v1/mes/qi/travelers/{itp_seq}/print").status_code == 200  # 통제기술 상한
