"""매일 배치 `WD.QUAL.DAILY`(04 7.16절)와 일일 알림 대상 추출(7.17절 WD-QUAL-SOON·WD-QUAL-EXPIRED). 송지호 견본의 날짜별 판정."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.db.engine import bind_session

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.nt.services import nt_daily
from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyJob, SyJobRun
from mes.modules.wd.jobs import qual_daily
from mes.modules.wd.jobs.qual_daily import wd_ext_qual_expired, wd_ext_qual_soon
from mes.modules.wd.models import WdQualHist, WdQualState, WdWelder, WdWps, WdWpsRev

from ..md.docs_util import principal
from .helpers import add_log, add_wpq, make_welder, make_wps


@pytest.fixture()
def song(db, make_worker, make_user):
    wk = make_worker("TQ-D1", plant="P1", ext=True, contract_to=date(2027, 2, 28), name="송시험")
    with db() as s:
        w = make_welder(s, wk, "T-D19")
        add_wpq(s, w, "GTAW", date(2025, 3, 10))
        for d in (date(2025, 8, 1), date(2026, 1, 15), date(2026, 7, 8)):
            add_log(s, w, "GTAW", d)
        return {"worker": wk, "welder": w.welder_seq, "manual": make_user("tq_d_run", groups=["SYSADMIN"], plant="P1").user_seq}


def run(song, day: date, hour_min=(5, 10)) -> int:
    with clock.freeze(datetime(day.year, day.month, day.day, *hour_min)):
        return run_task_now("WD.QUAL.DAILY", manual_by=song["manual"], params={"base_date": day.isoformat()})


def mine(s, song):
    return list(s.scalars(select(WdQualHist).where(WdQualHist.welder_seq == song["welder"]).order_by(WdQualHist.hist_seq)))


def test_job_registered_with_prereq(db):  # 04 4.7: 05:10, 선행 SY.MD.CHECK
    assert JOBS["WD.QUAL.DAILY"].prereq == ("SY.MD.CHECK",) and JOBS["WD.WATCH"].prereq == ()  # WD.WATCH는 용접 기록 쪽(jobs/watch.py)
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "WD.QUAL.DAILY")).one()
        assert "SY.MD.CHECK" in (j.prereq_tasks or "")


def test_song_timeline_states_and_run_record(db, song):  # 7.16 2·3·5, 7.18 송지호: 2026-12-09 만료임박, 2027-01-08 만료. 실행 기록에 판정 수·바뀐 수
    run_seq = run(song, date(2026, 12, 9))
    with db() as s:
        h = mine(s, song)[-1]
        assert (code_name(h.event), code_name(h.from_state), code_name(h.to_state)) == ("판정변경", "유효", "만료임박")
        assert h.job_run_seq == run_seq and h.expire_date == date(2027, 1, 8) and h.last_used_date == date(2026, 7, 8)
        st = s.get(WdQualState, (song["welder"], h.process))
        assert code_name(st.qual_state) == "만료임박" and st.judged_job_run_seq == run_seq
        run_row = s.get(SyJobRun, run_seq)
        assert "판정" in run_row.mes_detail and "만료임박 1" in run_row.mes_detail
    n_hist = len(_hists(db, song))
    run(song, date(2026, 12, 10))  # 바뀐 것이 없으면 이력도 없다
    assert len(_hists(db, song)) == n_hist
    run(song, date(2027, 1, 8))
    with db() as s:
        h = mine(s, song)[-1]
        assert (code_name(h.from_state), code_name(h.to_state)) == ("만료임박", "만료") and h.at.date() == date(2027, 1, 8)


def _hists(db, song):
    with db() as s:
        return mine(s, song)


def test_stopped_welder_not_judged(db, song):  # 7.16 2: 대상은 상태 사용인 용접사
    with db() as s:
        s.get(WdWelder, song["welder"]).status = qual_daily.code("4517", "정지", session=s)
    before = len(_hists(db, song))
    run(song, date(2026, 12, 9))
    assert len(_hists(db, song)) == before


def test_error_isolated_per_welder(db, song, make_worker, monkeypatch):  # 7.16 5: 한 용접사의 오류는 실행 기록에 남기고 다음으로 간다
    wk2 = make_worker("TQ-D2", plant="P1")
    with db() as s:
        w2 = make_welder(s, wk2, "T-D20")
        add_wpq(s, w2, "GTAW", date(2026, 7, 8))
    real = qual_daily.qual_refresh

    def flaky(welder_seq, *a, **k):
        if welder_seq == song["welder"]:
            raise RuntimeError("판정 실패")
        return real(welder_seq, *a, **k)

    monkeypatch.setattr(qual_daily, "qual_refresh", flaky)
    run_seq = run(song, date(2026, 12, 9))
    with db() as s:
        r = s.get(SyJobRun, run_seq)
        assert r.error_count == 1 and "T-D19" in r.mes_detail
        st2 = s.get(WdQualState, (w2.welder_seq, qual_daily.code("4501", "GTAW", session=s)))
        assert st2 is not None and st2.judged_job_run_seq == run_seq  # 다음 용접사는 판정됐다


def test_wps_effective_step(db, song):  # 7.16 1: 승인이고 시행일 ≤ 오늘인 개정을 유효로
    with db() as s:
        w = make_wps(s, "WPS-TD-1", status="승인", effective_date=date(2026, 12, 5))
        rev = w.rev.wps_rev_seq
    run(song, date(2026, 12, 9))
    with db() as s:
        assert code_name(s.get(WdWpsRev, rev).status) == "유효"


def _soon_expired(db, day):
    with db() as s, bind_session(s):
        return wd_ext_qual_soon(day), wd_ext_qual_expired(day)


def test_extractors_soon_remind_expired(db, song):  # 7.17: SOON = 그날 만료임박이 된 행 + 만료 7일 전, EXPIRED = 그날 만료가 된 행. 수신자·줄 틀 값
    run(song, date(2026, 12, 9))
    soon, expired = _soon_expired(db, date(2026, 12, 9))
    mine_soon = [r for r in soon if r[1]["ref_seq"] == song["welder"]]
    assert len(mine_soon) == 1 and not [r for r in expired if r[1]["ref_seq"] == song["welder"]]
    rec, target, params, dedup, imp, merge = mine_soon[0]
    assert params["stamp"] == "T-D19" and params["process"] == "GTAW" and params["days"] == 30 and params["expire_date"] == date(2027, 1, 8)
    assert target["ref_table"] == "wd_welder" and any(k == "U" for k, _ in rec)
    assert dedup.endswith(":2027-01-08:new")
    run(song, date(2027, 1, 1))
    soon, _ = _soon_expired(db, date(2027, 1, 1))
    again = [r for r in soon if r[1]["ref_seq"] == song["welder"]]
    assert len(again) == 1 and again[0][2]["days"] == 7 and again[0][3].endswith(":d7")  # 같은 날 새로 임박이 된 것이 아니라 7일 전 알림
    run(song, date(2027, 1, 8))
    soon, expired = _soon_expired(db, date(2027, 1, 8))
    ex = [r for r in expired if r[1]["ref_seq"] == song["welder"]]
    assert len(ex) == 1 and ex[0][3].endswith(":2027-01-08") and not [r for r in soon if r[1]["ref_seq"] == song["welder"]]
    assert ex[0][2]["stamp"] == "T-D19"


def test_nt_daily_creates_items(db, song):  # 7.17: 01 NT.DAILY가 이 추출 처리를 불러 알림을 넣는다(필수 규칙 만료)
    run(song, date(2027, 1, 8))
    with db() as s:
        nt_daily(date(2027, 1, 8), session=s)
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "WD-QUAL-EXPIRED")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert any("연속성 만료 2027-01-08" in i.message and "T-D19" in i.message for i in items)
