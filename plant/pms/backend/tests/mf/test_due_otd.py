"""납기 판정 (05 7.6절, 4.2절, 7.9절 시연), 호기별 납기 예측 `unit_due_status`(9.1절), 납기 준수율 `otd_rate`(7.7절), MF-03·MF-04(7.8절)."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from pms.modules.mf import due
from pms.modules.mf import services as mf
from pms.modules.mf.models import MfNcr, MfUnit
from pms.modules.pj.models import PjProject, WbTask

from ..gr.grkit import join, mkproj
from .mfkit import add_procure, add_ship_milestone, items
from .mfkit import unit as mkunit
from .test_mat_alert import mkmat

D = date


def judge_name(u: MfUnit) -> str | None:
    return code_name(u.due_judge_cd) if u.due_judge_cd else None


# ---------------------------------------------------------------- 7.6 판정표


@pytest.mark.parametrize("due_date,base,fl,expect", [
    (D(2027, 3, 31), D(2027, 4, 1), 20, "지연"),        # 기준일 > 납품예정일: 여유가 커도 지연이 먼저
    (D(2027, 3, 31), D(2027, 4, 1), -3, "지연"),        # 지연이 위험보다 먼저
    (D(2027, 3, 31), D(2027, 3, 31), -1, "위험"),       # 납기 당일은 아직 지연이 아니다
    (D(2027, 3, 31), D(2027, 1, 15), -5, "위험"),       # 여유 < 0
    (D(2027, 3, 31), D(2027, 1, 15), 0, "주의"),        # 0 ≤ 여유 < 14
    (D(2027, 3, 31), D(2027, 1, 15), 13, "주의"),
    (D(2027, 3, 31), D(2027, 1, 15), 14, "예정"),       # 여유 14일 이상
    (D(2027, 3, 31), D(2027, 1, 15), 16, "예정"),
    (D(2027, 3, 31), D(2027, 1, 1), 9, "주의"),         # 납기까지 89일: 90일 안
    (D(2027, 3, 31), D(2026, 12, 31), 9, "주의"),       # 정확히 90일
    (D(2027, 3, 31), D(2026, 12, 30), 9, "예정"),       # 91일: 90일 밖은 작은 여유여도 예정
    (D(2027, 3, 31), D(2027, 1, 15), None, "예정"),     # 출하 마일스톤 없음
])
def test_7_6_decision_table(due_date, base, fl, expect):
    """# 05 7.6 납기 판정표(위에서부터): 지연 → 위험 → 주의 → 예정. 90일 창·14일 문턱 경계."""
    u = MfUnit(deliv_plan_date=due_date, ship_status="N")
    assert due.decide(u, {"due_float": fl} if fl is not None else None, base, 14, 90) == expect


def test_7_6_settings_change_thresholds(db, mfw):
    """# 05 3.2: `MF_DUE_WARN_DAYS`·`MF_DUE_WARN_WINDOW`가 문턱이다(설정을 바꾸면 판정이 바뀐다)."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("MF_DUE_WARN_DAYS", 20, session=s)
        set_config("MF_DUE_WARN_WINDOW", 30, session=s)
        assert due.due_params(s) == (20, 30)
        u = MfUnit(deliv_plan_date=D(2027, 3, 31), ship_status="N")
        assert due.decide(u, {"due_float": 16}, D(2027, 3, 10), *due.due_params(s)) == "주의"
        assert due.decide(u, {"due_float": 16}, D(2027, 2, 1), *due.due_params(s)) == "예정"


# ---------------------------------------------------------------- 7.9 시연: 2호기 예정 → 위험 → 주의 + MF-03


def test_7_9_demo_unit2_judge_path_and_mf03(db, mfw):
    """# 05 7.9: 2호기 출하 여유 +16(예정) → 01-13 Over-run 반영으로 −5(위험) + MF-03(PM·PMO) → 01-15 변경계획으로 +9(주의, 좋아진 변화라 MF-03 없음). 판정 근거(예상 출하일·여유·마일스톤)가 남는다."""
    with db() as s:
        ms = add_ship_milestone(s, mfw, "u2", fc_to=D(2027, 3, 15))
        s.get(MfUnit, mfw["u2"]).deliv_plan_date = D(2027, 3, 31)
        r = due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 11))
        u = s.get(MfUnit, mfw["u2"])
        assert judge_name(u) == "예정" and (u.judge_float_days, u.judge_ship_date, u.ship_ms_key) == (16, D(2027, 3, 15), ms.task_key)
        assert items(s, "MF-03", mfw["pjt"]) == [] and u.judged_at is not None
        ms.fc_to = D(2027, 4, 5)                                     # 02 recalc_forecast의 결과: 예상 출하일 04-05, 여유 −5
        r = due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 13))
        assert [(c["unit_seq"], c["before"], c["after"]) for c in r["changed"]] == [(mfw["u2"], "예정", "위험")]
        assert judge_name(u) == "위험" and (u.judge_float_days, u.judge_ship_date) == (-5, D(2027, 4, 5))
        got = items(s, "MF-03", mfw["pjt"])
        assert {x.recipient_seq for x in got} == {mfw["pm"], mfw["pmo"]} and len(got) == 2
        assert "2호기" in got[0].message and "예정" in got[0].message and "위험" in got[0].message and "2027-03-31" in got[0].message and "-5" in got[0].message
        assert got[0].link_url == f"/projects/{mfw['pjt']}/units?unit={mfw['u2']}" and got[0].ref_table == "mf_unit" and got[0].ref_seq == mfw["u2"]
        ms.fc_to = D(2027, 3, 22)                                    # Catch-Up Plan 뒤: 여유 +9, 납기까지 75일(90일 안)
        r = due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 15))
        assert [(c["before"], c["after"]) for c in r["changed"]] == [("위험", "주의")] and judge_name(u) == "주의" and u.judge_float_days == 9
        assert len(items(s, "MF-03", mfw["pjt"])) == 2               # 좋아진 변화라 보내지 않는다


def test_7_8_mf03_not_resent_and_delay_escalation(db, mfw):
    """# 05 7.8 MF-03: 판정이 바뀐 날에만(같은 판정을 다시 돌려도 안 보낸다), 위험에서 지연으로 바뀐 날도 보낸다. 예정·주의에서 바로 지연도 보낸다."""
    with db() as s:
        ms = add_ship_milestone(s, mfw, "u2", fc_to=D(2027, 4, 5))
        s.get(MfUnit, mfw["u2"]).deliv_plan_date = D(2027, 3, 31)
        s.get(MfUnit, mfw["u1"]).deliv_plan_date = D(2027, 6, 30)
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 13))
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 13))
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 14))
        assert len(items(s, "MF-03", mfw["pjt"])) == 2
        r = due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 4, 1))      # 납품예정일 경과: 위험 → 지연
        assert [(c["before"], c["after"]) for c in r["changed"]] == [("위험", "지연")]
        assert len(items(s, "MF-03", mfw["pjt"])) == 4
        # 1호기: 판정 이력이 없다가 바로 지연이면 `예정`에서 바뀐 것으로 보고 보낸다
        s.get(MfUnit, mfw["u1"]).deliv_plan_date = D(2027, 3, 1)
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 4, 2))
        assert len(items(s, "MF-03", mfw["pjt"])) == 6


def test_7_6_shipped_units_are_not_rejudged_daily(db, mfw):
    """# 05 4.2·7.6: 납품한 호기의 판정(준수·지연납품)은 출고를 받을 때 정해지고 매일 배치가 다시 판정하지 않는다."""
    with db() as s:
        u = s.get(MfUnit, mfw["u1"])
        u.ship_status, u.deliv_date, u.base_due_date, u.due_judge_cd = "Y", D(2026, 12, 15), D(2026, 12, 15), code("5008", "준수")
        r = due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 6, 1))
        assert r["judged"] == 1 and judge_name(u) == "준수"      # 2호기만 판정 대상


def test_7_6_unit_without_ship_milestone_is_planned(db, mfw):
    """# 05 7.6 2: 출하 마일스톤이 없는 호기는 예상 출하일이 없어 `예정`(05-09에 `출하 마일스톤 없음`). 판정 근거 칸은 비운다."""
    with db() as s:
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 15))
        u = s.get(MfUnit, mfw["u2"])
        assert judge_name(u) == "예정" and (u.ship_ms_key, u.judge_ship_date, u.judge_float_days) == (None, None, None)


# ---------------------------------------------------------------- 9.1 unit_due_status


def test_9_1_unit_due_status_rows_and_causes(db, mfw, monkeypatch):
    """# 05 9.1 `unit_due_status`: 호기마다 현재 납품예정일·예상 출하일·출하 여유(02 지금 값)·판정·납품일·지연 원인(NCR > 조달 > Over-run > 작업 지연 순). 프로젝트 줄은 주의·위험·지연 호기 수."""
    with db() as s:
        pr = add_procure(s, mfw)
        add_ship_milestone(s, mfw, "u2", fc_to=D(2027, 4, 5))
        s.get(MfUnit, mfw["u2"]).deliv_plan_date = D(2027, 3, 31)
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 13), notify=False)
        weld = s.get(WbTask, mfw["tseq"][3])
        weld.total_float, weld.dept_seq = -5, None            # 02의 여유가 문턱(14)보다 작은 미완료 작업
        s.get(WbTask, pr["use_seq"]).total_float = 3
        s.add(MfNcr(pjt_seq=mfw["pjt"], ncr_no="NCR-X", task_key=weld.task_key, unit_seq=mfw["u2"], is_open=True, link_src="A", sec_grade=code("1008", "사내"),
                    data_origin=code("1009", "자사")))
        m = mkmat(s, mfw)
        from pms.modules.mf import mat as mat_mod
        from pms.modules.mf import mat_alert

        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=None, use_task_key=pr["use_key"], user_seq=mfw["pm"])
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=D(2027, 1, 13))
        import pms.modules.wk.services as wks

        monkeypatch.setattr(wks, "wk_open_overruns", lambda s_, pjt, effective_only=True: [{"overrun_seq": 77, "task_key": weld.task_key}])
        out = mf.unit_due_status(s, pjt_seqs=[mfw["pjt"]], base_date=D(2027, 1, 13))
        by = {r["unit_seq"]: r for r in out["units"]}
        u2 = by[mfw["u2"]]
        assert (u2["due_date"], u2["fc_ship_date"], u2["float_days"], u2["judge"], u2["deliv_date"]) == (D(2027, 3, 31), D(2027, 4, 5), -5, "위험", None)
        assert u2["ship_ms_key"] and u2["judged_at"] is not None and u2["erp_unit_no"] == "MFW-1-02"
        kinds = [(c["kind"], c["ref_key"]) for c in u2["causes"]]
        ncr_seq = s.scalars(select(MfNcr.ncr_seq).where(MfNcr.ncr_no == "NCR-X")).one()
        assert kinds == [("NCR", ncr_seq), ("조달", m.mat_seq), ("Over-run", 77)]
        assert all(c["task_key"] for c in u2["causes"])
        assert by[mfw["u1"]]["causes"] == [] and by[mfw["u1"]]["judge"] == "예정"
        assert out["projects"] == [{"pjt_seq": mfw["pjt"], "latest_due_date": D(2027, 3, 31), "caution_cnt": 0, "risk_cnt": 1, "delay_cnt": 0, "unit_cnt": 2, "shipped_cnt": 0}]
        assert mf.unit_due_status(s, pjt_seqs=[]) == {"units": [], "projects": []}


def test_9_1_task_delay_cause(db, mfw):
    """# 05 9.1 지연 원인 `작업 지연`: 문턱보다 여유가 작은 미완료 작업이 03 `wk_task_state`의 지연(`delay_days` > 0)이다."""
    from pms.modules.wk.models import WkTaskState

    with db() as s:
        t = s.get(WbTask, mfw["tseq"][2])
        t.total_float, t.status_cd = 2, code("3010", "지연")
        s.add(WkTaskState(task_seq=t.task_seq, pjt_seq=mfw["pjt"], task_key=t.task_key, status_cd=code("3010", "지연"), work_status_cd=code("3020", "지연진행"),
                          delay_days=18))
        s.flush()
        u2 = [r for r in mf.unit_due_status(s, pjt_seqs=[mfw["pjt"]])["units"] if r["unit_seq"] == mfw["u2"]][0]
        assert [(c["kind"], c["ref_key"]) for c in u2["causes"]] == [("작업 지연", t.task_key)]
        t.status_cd = code("3010", "완료")                         # 완료된 작업은 원인이 아니다
        s.flush()
        assert [r for r in mf.unit_due_status(s, pjt_seqs=[mfw["pjt"]])["units"] if r["unit_seq"] == mfw["u2"]][0]["causes"] == []


# ---------------------------------------------------------------- 7.7 납기 준수율


def otd_world(s, w):
    """시연 견본 + 보조 프로젝트: 시연 기준일 D = 2027-01-18. 1호기는 12-15에 납품(준수)."""
    u1 = s.get(MfUnit, w["u1"])
    u1.deliv_plan_date = u1.orig_deliv_date = u1.base_due_date = D(2026, 12, 15)
    u1.ship_status, u1.deliv_date, u1.due_judge_cd = "Y", D(2026, 12, 15), code("5008", "준수")
    s.flush()


def test_7_7_demo_100_percent(db, mfw):
    """# 05 7.7 견본: 기준일 2027-01-18, 기간 최근 12개월(2026-02-01 ~ 2027-01-18). 1호기 준수, 2호기(03-31)·3·4호기는 납기가 기준일 뒤라 제외 → 대상 1, 준수 1, 율 100.0, 목표 85."""
    with db() as s:
        otd_world(s, mfw)
        r = mf.otd_rate(s, date_from=D(2026, 2, 1), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]])
        assert r == {"target_cnt": 1, "ok_cnt": 1, "late_cnt": 0, "unshipped_late_cnt": 0, "rate": 100.0, "target_rate": 85, "months": []}


def test_7_7_late_and_unshipped_late_count_as_miss(db, mfw):
    """# 05 7.7: 미준수 = 지연납품 + 기준일에 아직 미납품인 호기(미납품 지연). 납기보다 먼저 납품해도 기준 납기가 속한 기간에 센다."""
    with db() as s:
        otd_world(s, mfw)
        p = s.get(PjProject, mfw["pjt"])
        u3 = mkunit(s, p, "MFW-1-03", 3, due=D(2026, 11, 30))     # 11-30 납기, 12-05 납품: 지연납품
        u3.ship_status, u3.deliv_date, u3.base_due_date = "Y", D(2026, 12, 5), D(2026, 11, 30)
        u4 = mkunit(s, p, "MFW-1-04", 4, due=D(2026, 12, 20))     # 납기 지남, 미납품: 미납품 지연
        u5 = mkunit(s, p, "MFW-1-05", 5, due=D(2027, 2, 10))      # 납기 전 납품(2027-01-10): 기준 납기(02-10)가 기준일 뒤라 대상 아님
        u5.ship_status, u5.deliv_date, u5.base_due_date = "Y", D(2027, 1, 10), D(2027, 2, 10)
        s.flush()
        r = mf.otd_rate(s, date_from=D(2026, 2, 1), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]])
        assert (r["target_cnt"], r["ok_cnt"], r["late_cnt"], r["unshipped_late_cnt"], r["rate"]) == (3, 1, 1, 1, 33.3)
        rows = {x["unit"].erp_unit_no: x for x in due.otd_units(s, date_from=D(2026, 2, 1), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]])}
        assert {k: v["outcome"] for k, v in rows.items() if v["counted"]} == {"MFW-1-01": "준수", "MFW-1-03": "지연납품", "MFW-1-04": "미납품 지연"}
        assert rows["MFW-1-05"]["counted"] is False and rows["MFW-1-02"]["counted"] is False


def test_7_7_period_and_base_date(db, mfw):
    """# 05 7.7: 기준 납기가 기간 안인 호기만 센다. 기준일은 기본 min(기간 끝, 오늘)이라 아직 납기가 오지 않은 호기는 넣지 않는다."""
    with db() as s:
        otd_world(s, mfw)
        r = mf.otd_rate(s, date_from=D(2026, 12, 16), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]])
        assert r["target_cnt"] == 0 and r["rate"] is None                  # 12-15는 기간 밖: 대상 0이면 `—`(None)
        r = mf.otd_rate(s, date_from=D(2026, 12, 1), date_to=D(2027, 6, 30), base_date=D(2027, 3, 31), pjt_seqs=[mfw["pjt"]])
        assert (r["target_cnt"], r["ok_cnt"], r["unshipped_late_cnt"], r["rate"]) == (2, 1, 1, 50.0)       # 2호기 납기 03-31 ≤ 기준일, 미납품


def test_7_7_base_current_vs_original(db, mfw):
    """# 05 7.7·3.2: 기준 납기 `현재`는 지금 납품예정일, `최초`는 처음 받은 값. 납품한 호기는 납품 때 고정한 값(설정 기준일 때)을 쓴다."""
    with db() as s:
        u2 = s.get(MfUnit, mfw["u2"])
        u2.orig_deliv_date, u2.deliv_plan_date = D(2027, 1, 10), D(2027, 3, 31)        # 납기를 계약상 뒤로 합의했다
        cur = mf.otd_rate(s, date_from=D(2027, 1, 1), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]], due_base="현재")
        orig = mf.otd_rate(s, date_from=D(2027, 1, 1), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]], due_base="최초")
        assert cur["target_cnt"] == 0 and (orig["target_cnt"], orig["unshipped_late_cnt"], orig["rate"]) == (1, 1, 0.0)


def test_7_7_hold_project_unshipped_excluded(db, mfw):
    """# 05 7.7 빼는 것: 홀드(ERP 중단) 프로젝트의 미납품 호기는 대상에서 뺀다(납품한 호기는 센다)."""
    with db() as s:
        otd_world(s, mfw)
        p = s.get(PjProject, mfw["pjt"])
        mkunit(s, p, "MFW-1-03", 3, due=D(2026, 12, 20))
        s.get(PjProject, mfw["pjt"]).mgmt_status_cd = code("2002", "홀드")
        r = mf.otd_rate(s, date_from=D(2026, 2, 1), date_to=D(2027, 1, 18), base_date=D(2027, 1, 18), pjt_seqs=[mfw["pjt"]])
        assert (r["target_cnt"], r["ok_cnt"], r["unshipped_late_cnt"]) == (1, 1, 0)


def test_7_7_rounding_half_up_and_scope_filters(db, mfw, make_user):
    """# 05 7.7 준수율: 소수 첫째 자리 반올림(6.25 → 6.3). 범위는 전사·사업부·매출처·프로젝트. 빈 목록은 아무것도 보지 않는다(전사 값을 주지 않는다)."""
    with db() as s:
        p = mkproj(s, "OTD-ROUND", pm=mfw["pm"], pmo=mfw["pmo"], name="반올림")
        p.biz_unit_cd, p.cust_cd = "ZZ-BU", "ZZ-CUST"
        for i in range(16):
            u = mkunit(s, p, f"OTD-ROUND-{i + 1:02d}", i + 1, due=D(2026, 6, 1))
            if i == 0:
                u.ship_status, u.deliv_date, u.base_due_date = "Y", D(2026, 6, 1), D(2026, 6, 1)
        s.flush()
        kw = dict(date_from=D(2026, 6, 1), date_to=D(2026, 6, 30), base_date=D(2026, 6, 30))
        assert mf.otd_rate(s, pjt_seqs=[p.pjt_seq], **kw)["rate"] == 6.3 and mf.otd_rate(s, biz_unit_cd="ZZ-BU", **kw)["target_cnt"] == 16
        assert mf.otd_rate(s, cust_cd="ZZ-CUST", **kw)["rate"] == 6.3 and mf.otd_rate(s, biz_unit_cd="ZZ-BU", cust_cd="NO-CUST", **kw)["target_cnt"] == 0
        assert mf.otd_rate(s, **kw)["target_cnt"] >= 16                         # 전사
        assert mf.otd_rate(s, pjt_seqs=[], **kw)["target_cnt"] == 0
        assert mf.otd_rate(s, pjt_seqs=[p.pjt_seq], date_from=D(2026, 6, 1), date_to=D(2026, 6, 30))["target_cnt"] == 16        # 기준일 기본 = min(기간 끝, 오늘)


def test_7_7_monthly_series(db, mfw):
    """# 05 5.13·7.7 월별: 달마다 같은 식(기간 = 그 달, 기준일 = min(그 달 말일, 기준일)). 지난달 값은 다시 계산해도 같다."""
    with db() as s:
        p = mkproj(s, "OTD-MON", pm=mfw["pm"], pmo=mfw["pmo"], name="월별")
        jan = mkunit(s, p, "OTD-MON-01", 1, due=D(2027, 1, 10))
        jan.ship_status, jan.deliv_date, jan.base_due_date = "Y", D(2027, 1, 9), D(2027, 1, 10)
        mkunit(s, p, "OTD-MON-02", 2, due=D(2027, 1, 20))           # 미납품 지연
        mkunit(s, p, "OTD-MON-03", 3, due=D(2026, 12, 20)).ship_status = "N"
        dec = mkunit(s, p, "OTD-MON-04", 4, due=D(2026, 12, 5))
        dec.ship_status, dec.deliv_date, dec.base_due_date = "Y", D(2026, 12, 6), D(2026, 12, 5)
        s.flush()
        r = mf.otd_rate(s, date_from=D(2026, 12, 1), date_to=D(2027, 1, 31), base_date=D(2027, 1, 31), pjt_seqs=[p.pjt_seq], monthly=True)
        assert [(m["ym"], m["target_cnt"], m["ok_cnt"], m["late_cnt"], m["unshipped_late_cnt"], m["rate"]) for m in r["months"]] == [
            ("202612", 2, 0, 1, 1, 0.0), ("202701", 2, 1, 0, 1, 50.0)]
        assert (r["target_cnt"], r["ok_cnt"], r["rate"]) == (4, 1, 25.0)
        again = mf.otd_rate(s, date_from=D(2026, 12, 1), date_to=D(2026, 12, 31), base_date=D(2026, 12, 31), pjt_seqs=[p.pjt_seq])
        assert (again["target_cnt"], again["rate"]) == (2, 0.0)           # 12월만 다시 계산해도 같다


# ---------------------------------------------------------------- 7.8 MF-04


def test_7_8_mf04_due_soon_d30_d7(db, mfw):
    """# 05 7.8 MF-04: 미납품 호기의 현재 납품예정일이 기준일의 D-30·D-7(`MF_DUE_SOON_DAYS`)인 날 PM에게. 납품한 호기·진행이 아닌 프로젝트·다른 날은 없다."""
    with db() as s:
        s.get(MfUnit, mfw["u1"]).deliv_plan_date = D(2027, 3, 1)
        s.get(MfUnit, mfw["u2"]).deliv_plan_date = D(2027, 3, 31)
        out = mf.mf_extract_due_soon(s, base_date=D(2027, 1, 30))              # 3/1 − 1/30 = 30일
        assert [(o[0], o[2]["unit_text"], o[2]["days_left"], o[2]["due_date"]) for o in out] == [([mfw["pm"]], "1호기", 30, "2027-03-01")]
        assert out[0][1] == {"pjt_seq": mfw["pjt"], "ref_table": "mf_unit", "ref_seq": mfw["u1"]} and out[0][3] == f"{mfw['u1']}:30:2027-03-01"
        assert [o[2]["days_left"] for o in mf.mf_extract_due_soon(s, base_date=D(2027, 2, 22))] == [7]       # 3/1 − 2/22 = 7
        assert mf.mf_extract_due_soon(s, base_date=D(2027, 2, 1)) == []
        s.get(MfUnit, mfw["u1"]).ship_status = "Y"
        assert mf.mf_extract_due_soon(s, base_date=D(2027, 2, 22)) == []
        s.get(MfUnit, mfw["u1"]).ship_status = "N"
        s.get(PjProject, mfw["pjt"]).mgmt_status_cd = code("2002", "홀드")
        assert mf.mf_extract_due_soon(s, base_date=D(2027, 2, 22)) == []


def test_7_8_mf04_setting_list_changes_days(db, mfw):
    """# 05 3.2: `MF_DUE_SOON_DAYS`는 쉼표로 나눈 정수 목록이다(바꾸면 그 날에 알린다)."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("MF_DUE_SOON_DAYS", "14, 3", session=s)
        s.get(MfUnit, mfw["u1"]).deliv_plan_date = D(2027, 3, 1)
        assert [o[2]["days_left"] for o in mf.mf_extract_due_soon(s, base_date=D(2027, 2, 15))] == [14]
        assert mf.mf_extract_due_soon(s, base_date=D(2027, 1, 30)) == []


def test_7_8_mf04_through_nt_daily(db, mfw):
    """# 05 7.8 MF-04: 09:00 NT.DAILY의 대상 추출로 등록되어 알림이 생긴다(PM에게 메일 규칙, 같은 기준일에 다시 돌려도 한 번)."""
    from pms.modules.sy.nt_mail import run_daily

    with db() as s:
        s.get(MfUnit, mfw["u1"]).deliv_plan_date = D(2027, 6, 30)
        s.get(MfUnit, mfw["u2"]).deliv_plan_date = D(2027, 3, 31)
        run_daily(s, D(2027, 3, 24))
        run_daily(s, D(2027, 3, 24))
        got = items(s, "MF-04", mfw["pjt"])
        assert [(x.recipient_seq, x.link_url) for x in got] == [(mfw["pm"], f"/projects/{mfw['pjt']}/units?unit={mfw['u2']}")]
        assert "7일 남았습니다" in got[0].message and "2호기" in got[0].message
