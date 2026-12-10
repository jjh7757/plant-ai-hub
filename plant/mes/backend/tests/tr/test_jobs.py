"""06 4.6·7.2·7.3·7.18절 예약 작업: `TR.INDEX.SYNC`(간격 5분)와 `RP.DAILY`의 2단계 "색인 대조", 알림 `TR-INDEX-LAG`."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.book.models import DbBook
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.rp.jobs import daily as rd
from mes.modules.rp.screens.s06_15 import parse_detail
from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyJob, SyJobRun
from mes.modules.tr import index_services as ix
from mes.modules.tr.jobs import sync as jobs
from mes.modules.tr.models import TrDiff, TrEdge, TrIndexRun, TrNode, TrSyncState

from .helpers import NOW, build_index, scene

DAY = date(2027, 1, 19)


def run(task: str, at: datetime = NOW, **params) -> int:
    with clock.freeze(at):
        return run_task_now(task, params=params or None)


def test_jobs_registered(db):  # 06 4.6: TR.INDEX.SYNC 간격 5분(선행 없음), RP.DAILY 단계 20 = 색인 대조
    assert "TR.INDEX.SYNC" in JOBS and JOBS["TR.INDEX.SYNC"].prereq == ()
    assert rd.STEPS[20][0] == "색인 대조" and rd.STEPS[20][2] == "warning" and rd.STEPS[20][1] is jobs.step_index_check
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "TR.INDEX.SYNC")).one()
        assert code_name(j.job_kind, session=s) == "간격" and j.interval_min == 5 and j.owner_doc == "06"


def test_sync_job_indexes_new_rows_and_records_run(db):  # 06 7.2: 새 원본을 색인에 반영하고 `sy_job_run`에 읽은 행·마디·간선 수를 남긴다
    with db() as s:
        sc = scene(s, "A")
    seq = run("TR.INDEX.SYNC")
    with db() as s:
        r = s.get(SyJobRun, seq)
        assert code_name(r.mes_result, session=s) == "성공" and r.error_count == 0 and r.processed_count > 10 and "마디" in r.mes_detail
        assert s.scalar(select(func.count()).select_from(TrNode).where(TrNode.node_key == sc.joints[0].joint_no)) == 1
        ir = s.scalars(select(TrIndexRun).order_by(TrIndexRun.run_seq.desc())).first()
        assert code_name(ir.run_kind, session=s) == "증분" and ir.job_run_seq == seq and ir.node_upserts > 10
    second = run("TR.INDEX.SYNC", NOW + timedelta(minutes=5))  # 바뀐 것이 없으면 줄을 남기지 않는다
    with db() as s:
        assert s.get(SyJobRun, second).processed_count > 0  # 겹쳐 읽은 행
        assert s.scalar(select(func.count()).select_from(TrIndexRun)) == 1


def test_sync_job_continues_when_batch_is_small(db):  # 06 3.2 tr.sync_batch_rows: 한 번의 실행이 이어 읽는다
    from mes.modules.sy.models import SyEnv

    with db() as s:
        sc = scene(s, "A")
        s.scalars(select(SyEnv).where(SyEnv.env_key == "tr.sync_batch_rows")).one().env_value = "2"
    run("TR.INDEX.SYNC")
    with db() as s:
        assert s.scalar(select(func.count()).select_from(TrNode).where(TrNode.node_key == sc.joints[1].joint_no)) == 1
        assert s.get(TrSyncState, "wd_joint").lag_min == 0


def test_lag_alert(db, make_user):  # 06 7.2 7·7.19: 워터마크 지연이 60분을 넘은 원천은 TR-INDEX-LAG(시스템관리자)
    u = make_user("tr_lag1", ["SYSADMIN"])
    with db() as s:
        assert ix.lag_alert(s, [("wd_joint", 61), ("mt_input", 30)]) >= 1
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "TR-INDEX-LAG")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert items and any("wd_joint" in i.message and "61분" in i.message for i in items)
        assert ix.lag_alert(s, [("mt_input", 30)]) == 0
        assert ix.lag_alert(s, [("wd_joint", 61)]) == 0  # 같은 날 같은 표는 한 번만(dedup_key)
    assert u.user_seq


def test_rp_daily_step_20_clean_and_fixes_drift(db):  # 06 7.18 2 색인 대조: 대상 호기를 비교해 차이를 찾고 재색인으로 해소한다. 실행 기록에 `차이=n`
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        j = s.scalars(select(TrNode).where(TrNode.node_key == sc.joints[0].joint_no)).one()
        j.state_text = "엉뚱"
        s.add(DbBook(book_no=f"DB-{sc.unit_no}", plant_seq=sc.plant, pjt_no=sc.pjt_no, unit_no=sc.unit_no, pjt_name="p", cust_name="c", unit_name="u", tmpl_seq=0,
                     status=code("6510", "조립중", session=s), base_date=DAY, sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s),
                     created_kind="수동", block_cnt=0, warn_cnt=0, changed_after_issue=False))  # 데이터북 조립중인 호기도 대상(7.3절 1번)
    seq = run("RP.DAILY", NOW + timedelta(days=1), base_date=DAY.isoformat())
    with db() as s:
        info = parse_detail(s.get(SyJobRun, seq).mes_detail)
        kv = info["steps"][20][1]
        assert info["steps"][20][0] == "색인 대조" and kv["차이"] == "1" and kv["해소"] == "1" and kv["재색인"] == "1" and kv["남은차이"] == "0"
        j = s.scalars(select(TrNode).where(TrNode.node_key == sc.joints[0].joint_no)).one()
        assert j.state_text == "검사대기"
        d = s.scalars(select(TrDiff)).one()
        assert code_name(d.status, session=s) == "해소" and d.unit_no == sc.unit_no
    seq2 = run("RP.DAILY", NOW + timedelta(days=2), base_date=DAY.isoformat())  # 이제는 맞다
    with db() as s:
        kv = parse_detail(s.get(SyJobRun, seq2).mes_detail)["steps"][20][1]
        assert kv["차이"] == "0" and kv["재색인"] == "0"


def test_rp_daily_step_20_failure_is_warning(db, monkeypatch):  # 06 7.18: 색인 대조가 실패하면 경고로 남기고 다음 단계로
    monkeypatch.setattr(ix, "daily_check", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("대조 실패 (시험)")))
    seq = run("RP.DAILY", NOW + timedelta(days=1), base_date=DAY.isoformat())
    with db() as s:
        r = s.get(SyJobRun, seq)
        assert r.warn_count >= 1 and r.error_count == 0 and "색인 대조(실패" in r.mes_detail
        assert 10 in parse_detail(r.mes_detail)["steps"]
