"""회계월마감 (ERP 05 5.20절, 4.5 월마감 순서, 7.5 마감 통제, 8절 Action권한)."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict

from erp.modules.ac import services
from erp.modules.ac import slip_services as ss
from erp.modules.ac.models import AcClose, AcSlipType
from erp.modules.co.models import CoClose
from tests.pu.pu_helpers import set_env

from .slipkit import acc_unit, make_slip, system_ctx

P = "/api/v1/ac/FrmWACMonthClose"
YM = "203203"


def _unit(db):
    with system_ctx(), db() as s:
        return acc_unit(s).acc_unit_seq


def _months(c, unit, year=2032):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "year": year}})
    assert r.status_code == 200, r.text
    return r.json()


def _row(c, unit, ym=YM):
    return {x["yyyymm"]: x for x in _months(c, unit)["sheets"]["months"]["rows"]}[ym]


def _act(c, unit, act, stage, *months):
    return c.post(f"{P}/actions/{act}", json={"rows": [{"yyyymm": m, "acc_unit_seq": unit} for m in months], "params": {"stage": stage}})


def _cost_close(db, unit, ym=YM):
    with system_ctx(), db() as s:
        s.add(CoClose(acc_unit_seq=unit, yyyymm=ym, close_kind=code("8004", "PJT", session=s), is_closed=True))


def test_def_and_twelve_rows_with_super_edit_head(acc, db):  # 5.20 시트 12행, 머리의 AC_SUPER_EDIT, 버튼 [마감처리][마감취소], Jump [시산표조회]
    unit = _unit(db)
    d = acc.get(f"{P}/def").json()["def"]
    assert [a["id"] for a in d["actions"]] == ["close", "cancel"] and [j["id"] for j in d["jumps"]] == ["to_trial"]
    assert [o["value"] for o in d["actions"][0]["params"][0]["options"]] == ["input", "approve", "super"]
    q = _months(acc, unit)
    rows = q["sheets"]["months"]["rows"]
    assert [r["yyyymm"] for r in rows] == [f"2032{m:02d}" for m in range(1, 13)]
    assert not any(r["input_closed"] or r["approve_closed"] or r["super_closed"] or r["cost_closed"] for r in rows)
    assert q["head"]["super_edit"] is True  # 기본은 켬
    set_env(db, "AC_SUPER_EDIT", "0")
    assert _months(acc, unit)["head"]["super_edit"] is False


def test_order_input_approve_super_and_reverse_cancel_5_20_1(acc, admin, db):  # 5.20 ① 순서는 입력 → 승인 → SuperUser, 취소는 역순
    unit = _unit(db)
    assert _act(acc, unit, "close", "approve", YM).status_code == 409  # 입력 전에 승인 불가
    assert _act(acc, unit, "close", "input", YM).status_code == 200
    r = _row(acc, unit)
    assert r["input_closed"] and r["input_closed_at"] and r["input_closed_by_nm"] and not r["approve_closed"]
    assert _act(acc, unit, "close", "input", YM).status_code == 409  # 이미 끝남
    assert _act(acc, unit, "close", "approve", YM).status_code == 200
    _cost_close(db, unit)
    assert _act(admin, unit, "close", "super", YM).status_code == 200
    r = _row(acc, unit)
    assert r["super_closed"] and r["super_closed_by_nm"] and r["cost_closed"] is True  # 원가마감여부(06, 회색)
    assert _act(admin, unit, "cancel", "input", YM).status_code == 409  # 역순: 승인·SuperUser가 먼저
    assert _act(admin, unit, "cancel", "approve", YM).status_code == 409
    assert _act(admin, unit, "cancel", "super", YM).status_code == 200
    assert _act(admin, unit, "cancel", "approve", YM).status_code == 200
    assert _act(admin, unit, "cancel", "input", YM).status_code == 200
    r = _row(acc, unit)
    assert not (r["input_closed"] or r["approve_closed"] or r["super_closed"]) and r["input_closed_at"] is None and r["input_closed_by_nm"] is None
    assert _act(admin, unit, "cancel", "input", YM).status_code == 409  # 끝나지 않은 단계


def test_approve_close_needs_no_unapproved_or_in_appr_slips_5_20_2(acc, db):  # 5.20 ② 전표승인 월마감은 그 달 미승인·결재중 전표가 0건이어야 한다
    unit = _unit(db)
    with system_ctx(), db() as s:
        plain = make_slip(s, "20320305-9001", date(2032, 3, 5), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)],
                          type_name="기초잔액", approved=False)
        appr = make_slip(s, "20320306-9001", date(2032, 3, 6), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)], approved=False)
        appr.appr_status = code("1008", "결재중")  # 일반전표 = 결재연동 유형
        other = make_slip(s, "20320405-9001", date(2032, 4, 5), [("10100", 3, 0, None, None), ("25300", 0, 3, "C00003", None)],
                          type_name="기초잔액", approved=False)  # 다른 달
        ids = (plain.slip_seq, appr.slip_seq, other.slip_seq)
    row = _row(acc, unit)
    assert row["unapproved_cnt"] == 1 and row["in_appr_cnt"] == 1
    assert _act(acc, unit, "close", "input", YM).status_code == 200
    r = _act(acc, unit, "close", "approve", YM)
    assert r.status_code == 409 and "미승인 전표 1건" in r.json()["message"] and "결재중 전표 1건" in r.json()["message"]
    with system_ctx(), db() as s:
        from erp.modules.ac.models import AcSlip

        s.get(AcSlip, ids[0]).is_approved = True
        s.get(AcSlip, ids[1]).appr_status = code("1008", "결재완료")
        s.get(AcSlip, ids[1]).is_approved = True
    assert _act(acc, unit, "close", "approve", YM).status_code == 200  # 4월의 미승인은 상관없다
    assert _row(acc, unit, "203204")["unapproved_cnt"] == 1


def test_super_close_needs_cost_close_and_super_action_5_20_3(acc, admin, db):  # 5.20 ③ 회계SuperUser 월마감은 06 프로젝트 제조원가마감이 끝나야, Action권한 AC.SUPERCLOSE
    unit = _unit(db)
    assert _act(acc, unit, "close", "input", YM).status_code == 200
    assert _act(acc, unit, "close", "approve", YM).status_code == 200
    assert _act(acc, unit, "close", "super", YM).status_code == 403  # 회계 그룹에는 AC.SUPERCLOSE가 없다(01 seed)
    r = _act(admin, unit, "close", "super", YM)
    assert r.status_code == 409 and "제조원가마감" in r.json()["message"]
    _cost_close(db, unit)
    assert _act(admin, unit, "close", "super", YM).status_code == 200
    assert _act(acc, unit, "cancel", "super", YM).status_code == 403
    assert _act(admin, unit, "cancel", "super", YM).status_code == 200


def test_closed_month_controls_slip_changes_7_5_and_5_20_4_5(db):  # 5.20 ④⑤, 7.5 전표입력·전표승인·SuperUser 월마감이 전표 처리를 막는 칸(`ac_close`)
    unit = _unit(db)
    d = date(2032, 3, 10)
    with system_ctx(), db() as s:
        t = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == "기초잔액")).one()
        ss.ensure_open(s, t, unit, d, op="write", has_cost=False, super_user=False)  # 열려 있다
        s.add(AcClose(acc_unit_seq=unit, yyyymm="203203", input_closed=True, approve_closed=True))
        s.flush()
        with pytest.raises(Conflict, match="전표입력 월마감"):
            ss.ensure_open(s, t, unit, d, op="write", has_cost=False, super_user=False)
        with pytest.raises(Conflict, match="전표승인 월마감"):
            ss.ensure_open(s, t, unit, d, op="approve", has_cost=False, super_user=False)
        ss.ensure_open(s, t, unit, d, op="write", has_cost=False, super_user=True)  # ④ 회계SuperUser는 SuperUser 월마감 전까지 고친다
        ss.ensure_open(s, t, unit, d, op="approve", has_cost=False, super_user=True)
        assert services.get_close_status(s, on_date=d, acc_unit_seq=unit).approve_closed is True
        s.get(AcClose, (unit, "203203")).super_closed = True
        s.flush()
        with pytest.raises(Conflict, match="회계SuperUser 월마감"):
            ss.ensure_open(s, t, unit, d, op="write", has_cost=False, super_user=True)  # SuperUser 월마감 뒤는 모두 막힌다
        with pytest.raises(Conflict, match="회계SuperUser 월마감"):
            services.assert_open(s, d, "SUPER", acc_unit_seq=unit)
        s.rollback()


def test_multi_months_all_or_nothing_and_input_checks(acc, db):  # 5.20 여러 달을 한 번에: 하나라도 막히면 아무것도 마감하지 않는다. 행·단계 검사
    unit = _unit(db)
    assert _act(acc, unit, "close", "input", "203201").status_code == 200
    r = _act(acc, unit, "close", "input", "203201", "203202")  # 1월은 이미 끝남
    assert r.status_code == 409 and _row(acc, unit, "203202")["input_closed"] is False
    assert _act(acc, unit, "close", "input", "203202", "203203").status_code == 200
    assert _row(acc, unit, "203203")["input_closed"]
    assert acc.post(f"{P}/actions/close", json={"rows": [], "params": {"stage": "input"}}).status_code == 422
    assert acc.post(f"{P}/actions/close", json={"rows": [{"yyyymm": "203204", "acc_unit_seq": unit}], "params": {}}).status_code == 422
    assert _act(acc, unit, "close", "NOPE", "203204").status_code == 422


def test_jump_to_trial_balance_and_permission(acc, db, make_user, login_as):  # 5.20 Jump [시산표조회], 읽기 권한이 없으면 못 연다
    unit = _unit(db)
    r = acc.post(f"{P}/jump/to_trial", json={"rows": [{"yyyymm": YM, "acc_unit_seq": unit}]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWACTrialBal",
                                                 "cond": {"acc_unit_seq": unit, "ym_from": YM, "ym_to": YM, "approved": "ALL"}}
    assert acc.post(f"{P}/jump/to_trial", json={"rows": []}).status_code == 422
    make_user("buyer", ["구매/수입"])
    assert login_as("buyer").post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "year": 2032}}).status_code == 403
