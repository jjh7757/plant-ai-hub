"""06 9.3절 제공 처리: 본문을 쓴 조회(`rs_pjt_mh`, `rs_mh_by`, `rp_load_get`)의 출력 모양과 아직 `@pending`인 처리(집계 셋)의 기본값 모양.
`pjt_seq`·`user_seq`는 02·01이 없어도 되는 임의 정수다."""

from datetime import date, datetime

import pytest

from plant_common.codes import code
from plant_common.errors import Invalid

from pms import pending as pending_mod
from pms.modules.rp import services as rp
from pms.modules.rp.models import EMPTY_TASK_KEY, RpUserLoad, RsLabor

MES, HR = "MES 노무실적", "인적자원실적"
RECV = datetime(2027, 1, 18, 1, 0)


def _labor(s, pjt, d, emp, mh, *, confirmed=False, src=MES, task_key=EMPTY_TASK_KEY, task_seq=None, user_seq=None, unit_seq=None,
           dept_seq=None, recv=RECV):
    s.add(RsLabor(pjt_seq=pjt, work_date=d, emp_no=emp, user_seq=user_seq, task_key=task_key, task_seq=task_seq, unit_seq=unit_seq,
                  dept_cd="D", dept_seq=dept_seq, src_cd=code("6011", src, session=s), mh=mh, is_confirmed=confirmed,
                  confirmed_at=recv if confirmed else None, sent_at=recv, received_at=recv))


# ---------------------------------------------------------------- rs_pjt_mh (06 7.13절, 9.3절)


def test_rs_pjt_mh_totals_and_shape(db):
    with db() as s:
        # 2026-12 확정, 2027-01 잠정, 취소(0), 기준일 당일 이후는 센 대상이 아니다
        _labor(s, 9301, date(2026, 12, 20), "E1", 100, confirmed=True, recv=datetime(2027, 1, 5))
        _labor(s, 9301, date(2026, 12, 21), "E2", 50.5, confirmed=True, recv=datetime(2027, 1, 5))
        _labor(s, 9301, date(2027, 1, 10), "E1", 8, recv=datetime(2027, 1, 11))
        _labor(s, 9301, date(2027, 1, 12), "E3", 0, recv=datetime(2027, 1, 13))  # 취소된 실적
        _labor(s, 9301, date(2027, 1, 18), "E1", 8, recv=datetime(2027, 1, 19))  # 기준일 당일은 뺀다
        _labor(s, 9302, date(2027, 1, 10), "E1", 999)  # 다른 프로젝트
        s.flush()
        got = rp.rs_pjt_mh(s, pjt_seq=9301, base_date=date(2027, 1, 18))
        assert set(got) == {"pjt_seq", "base_date", "mh_total", "mh_confirmed", "mh_provisional", "has_provisional", "by_src",
                            "last_confirmed_ym", "last_work_date", "last_recv_at", "src_note"}
        assert got["mh_total"] == 158.5 and got["mh_confirmed"] == 150.5 and got["mh_provisional"] == 8.0 and got["has_provisional"] is True
        assert got["by_src"] == [{"src_cd": code("6011", MES), "src": MES, "mh": 158.5}]
        assert got["last_confirmed_ym"] == "202612" and got["last_work_date"] == date(2027, 1, 10)
        assert got["last_recv_at"] == datetime(2027, 1, 13)  # 취소 행도 받은 시각에는 든다
        assert got["src_note"] == "MES 노무실적만(설계·PM 공수 없음)"
        # 기준일을 늦추면 당일 공수도 든다
        assert rp.rs_pjt_mh(s, pjt_seq=9301, base_date=date(2027, 1, 19))["mh_total"] == 166.5


def test_rs_pjt_mh_empty_and_unit_and_two_sources(db):
    with db() as s:
        none = rp.rs_pjt_mh(s, pjt_seq=9399, base_date=date(2027, 1, 18))
        assert none["mh_total"] == 0.0 and none["by_src"] == [] and none["last_confirmed_ym"] is None and none["last_work_date"] is None
        assert none["last_recv_at"] is None and none["has_provisional"] is False
        _labor(s, 9303, date(2027, 1, 5), "E1", 10, unit_seq=2, confirmed=True)
        _labor(s, 9303, date(2027, 1, 5), "E2", 6, unit_seq=3, src=HR, confirmed=True)
        s.flush()
        both = rp.rs_pjt_mh(s, pjt_seq=9303, base_date=date(2027, 1, 18))
        assert both["mh_total"] == 16.0 and {r["src"] for r in both["by_src"]} == {MES, HR} and both["src_note"] == "MES 노무실적과 인적자원실적"
        assert rp.rs_pjt_mh(s, pjt_seq=9303, base_date=date(2027, 1, 18), unit_seq=2)["mh_total"] == 10.0


# ---------------------------------------------------------------- rs_mh_by (06 7.13절 표)


def test_rs_mh_by_groups(db):
    with db() as s:
        _labor(s, 9401, date(2027, 1, 4), "E1", 8, user_seq=11, task_seq=21, task_key="k21", unit_seq=1, dept_seq=5)  # 월요일
        _labor(s, 9401, date(2027, 1, 5), "E1", 8, user_seq=11, task_seq=21, task_key="k21", unit_seq=1, dept_seq=5, confirmed=True)
        _labor(s, 9401, date(2027, 1, 5), "E2", 4, user_seq=12, task_seq=22, task_key="k22", unit_seq=2, dept_seq=5)
        _labor(s, 9401, date(2027, 1, 12), "E9", 6)  # 사람·작업·호기·부서 모두 못 찾음
        _labor(s, 9401, date(2027, 1, 13), "E1", 0, user_seq=11)  # 취소
        _labor(s, 9401, date(2027, 2, 1), "E1", 5, user_seq=11, task_seq=21, task_key="k21", dept_seq=5)
        s.flush()
        kw = dict(pjt_seqs=[9401], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31))
        by_task = rp.rs_mh_by(s, group_by="작업", **kw)
        assert [(r["key"], r["mh"], r["label"]) for r in by_task] == [(21, 16.0, None), (22, 4.0, None), (None, 6.0, "배정 밖 공수")]
        assert set(by_task[0]) == {"group_by", "key", "label", "mh", "has_provisional", "row_cnt"}
        assert by_task[0]["has_provisional"] is True and by_task[0]["row_cnt"] == 2 and by_task[1]["has_provisional"] is True
        by_user = rp.rs_mh_by(s, group_by="사람", **kw)
        assert [(r["key"], r["mh"], r["label"]) for r in by_user] == [(11, 16.0, None), (12, 4.0, None), (None, 6.0, "미등록 사번")]
        assert [(r["key"], r["mh"]) for r in rp.rs_mh_by(s, group_by="일", **kw)] == [
            (date(2027, 1, 4), 8.0), (date(2027, 1, 5), 12.0), (date(2027, 1, 12), 6.0)]
        assert [(r["key"], r["mh"]) for r in rp.rs_mh_by(s, group_by="주", **kw)] == [(date(2027, 1, 4), 20.0), (date(2027, 1, 11), 6.0)]
        # 월: 기간 밖(2월)은 뺀다. 넓히면 2월이 따로 묶인다
        assert [(r["key"], r["mh"]) for r in rp.rs_mh_by(s, group_by="월", pjt_seqs=[9401], date_from=date(2027, 1, 1),
                                                         date_to=date(2027, 2, 28))] == [("202701", 26.0), ("202702", 5.0)]
        assert [(r["key"], r["mh"], r["label"]) for r in rp.rs_mh_by(s, group_by="부서", **kw)] == [(5, 20.0, None), (None, 6.0, "부서 없음")]
        assert [(r["key"], r["label"]) for r in rp.rs_mh_by(s, group_by="호기", **kw)] == [(1, None), (2, None), (None, "호기 없음")]
        # 조건: 사람·작업 키로도 거른다
        assert [r["mh"] for r in rp.rs_mh_by(s, user_seqs=[12], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31), group_by="사람")] == [4.0]
        assert [r["key"] for r in rp.rs_mh_by(s, task_keys=["k22"], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31))] == [22]
        assert rp.rs_mh_by(s, pjt_seqs=[9499], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31)) == []


def test_rs_mh_by_rejects_bad_input(db):
    with db() as s:
        with pytest.raises(Invalid):
            rp.rs_mh_by(s, date_from=date(2027, 1, 1), date_to=date(2027, 1, 31))  # 조건이 하나도 없다
        with pytest.raises(Invalid):
            rp.rs_mh_by(s, pjt_seqs=[1], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31), group_by="분기")
        with pytest.raises(Invalid):
            rp.rs_mh_by(s, pjt_seqs=[1], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31), org_basis="미래")


# ---------------------------------------------------------------- rp_load_get (2차)


def test_rp_load_get(db):
    with db() as s:
        band = code("6008", "과부하", session=s)
        s.add_all([RpUserLoad(run_seq=_run_seq(s), user_seq=7001, dept_seq=1, work_date=date(2027, 1, 19), unit_sum=130, task_cnt=2, band_cd=band),
                   RpUserLoad(run_seq=_run_seq(s), user_seq=7001, dept_seq=1, work_date=date(2027, 1, 18), unit_sum=40.5, task_cnt=1,
                              band_cd=code("6008", "여유", session=s)),
                   RpUserLoad(run_seq=_run_seq(s), user_seq=7002, dept_seq=1, work_date=date(2027, 1, 18), unit_sum=100, task_cnt=1, band_cd=band)])
        s.flush()
        got = rp.rp_load_get(s, user_seq=7001, date_from=date(2027, 1, 18), date_to=date(2027, 1, 31))
        assert got["user_seq"] == 7001
        assert got["rows"] == [{"work_date": date(2027, 1, 18), "unit_sum": 40.5, "task_cnt": 1, "band_cd": code("6008", "여유"), "band": "여유"},
                               {"work_date": date(2027, 1, 19), "unit_sum": 130.0, "task_cnt": 2, "band_cd": band, "band": "과부하"}]
        assert rp.rp_load_get(s, user_seq=7001, date_from=date(2027, 2, 1), date_to=date(2027, 2, 5)) == {"user_seq": 7001, "rows": []}


def _run_seq(s):
    from pms.modules.rp.models import RpBatchRun

    r = RpBatchRun(batch_name="rp_load_calc", base_date=date(2027, 1, 18), run_kind_cd=code("6005", "정기", session=s),
                   status_cd=code("6004", "완료", session=s), started_at=datetime(2027, 1, 18, 6, 40))
    s.add(r)
    s.flush()
    return r.run_seq


# ---------------------------------------------------------------- @pending: 기본값이 독스트링의 모양 (뒤 절반 묶음의 처리만 남았다)


def test_pending_defaults_match_docstrings(db):
    pending_mod.CALLS.clear()
    with db() as s:
        assert rp.rp_daily_snapshot(s) == {"run_seq": None, "base_date": None, "status": None, "pjt_cnt": 0, "ew_new_cnt": 0,
                                           "ew_resolved_cnt": 0, "err_msg": None}
        assert rp.rp_load_calc(s) == {"run_seq": None, "base_date": None, "status": None, "user_load_cnt": 0, "dept_month_cnt": 0,
                                      "signal_cnt": 0, "unit_snap_cnt": 0, "err_msg": None}
        assert rp.rp_weekly_remind(s) == {"target_cnt": 0, "notified_cnt": 0}
    assert sum(pending_mod.CALLS.values()) == 3  # 불린 횟수가 남는다
    # 호출할 때마다 새 값을 만든다(공유된 가변 값이 아니다)
    with db() as s:
        a, b = rp.rp_daily_snapshot(s), rp.rp_daily_snapshot(s)
        a["pjt_cnt"] = 9
        assert b["pjt_cnt"] == 0 and a is not b


def test_pending_names_registered():
    names = {n.rsplit(".", 1)[1] for n in pending_mod.PENDING if n.startswith("pms.modules.rp.")}
    assert names == {"rp_daily_snapshot", "rp_load_calc", "rp_weekly_remind"}  # 앞 절반(수신·비용 요약)은 본문을 썼다


def test_front_half_services_are_real_not_pending(db):
    """# 06 9.3: `ct_receive_cost`·`rs_receive_labor`·`ct_pjt_summary`는 본문이 있다(`@pending` 기본값을 돌려주지 않는다). 빈 본문은 `invalid` 오류 한 줄, 조회자가 없으면 `forbidden`."""
    pending_mod.CALLS.clear()
    with db() as s:
        for fn in (rp.ct_receive_cost, rp.rs_receive_labor):
            got = fn(s, body={}, if_request_id="r")
            assert got["result"] == "ok" and got["processed"] == 0 and [(e["level"], e["code"]) for e in got["errors"]] == [("error", "invalid")]
        summary = rp.ct_pjt_summary(s, pjt_seq=1, viewer_user_seq=0)
        assert summary["forbidden"] is True and summary["reason"] == "forbidden" and summary["budget_total"] is None
        assert not any(getattr(f, "__pending__", False) for f in (rp.ct_receive_cost, rp.rs_receive_labor, rp.ct_pjt_summary))
    assert sum(pending_mod.CALLS.values()) == 0


def test_provided_services_cover_9_3_table():
    names = {"ct_receive_cost", "rs_receive_labor", "rs_pjt_mh", "rs_mh_by", "ct_pjt_summary", "rp_load_get", "rp_daily_snapshot",
             "rp_load_calc", "rp_weekly_remind"}
    assert all(callable(getattr(rp, n)) for n in names)
