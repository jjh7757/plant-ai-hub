"""06 자원·비용과 현황: 테이블 14개(6.1절)와 기준 seed 대조(3.1·3.2·3.3·3.5절, 01 7.8절·4.9절)."""

from datetime import date, datetime, time

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from plant_common.codes import code, code_name

from pms.modules.rp.models import (
    EMPTY_TASK_KEY, CtBudgetAcct, CtCostMonth, CtPjtBudget, RpBatchRun, RpPjtDaily, RsLabor,
)
from pms.modules.sy.models import NtRule, SyCode, SyCodeMajor, SyConfig, SyJob

CT_TABLES = {"ct_budget_acct", "ct_pjt_budget", "ct_cost_month"}
RS_TABLES = {"rs_labor"}
RP_TABLES = {"rp_batch_run", "rp_pjt_daily", "rp_early_warning", "rp_user_load", "rp_dept_month", "rp_signal_daily", "rp_unit_daily",
             "rp_weekly_report", "rp_weekly_item", "rp_month_report"}
PHASE1 = {"ct_budget_acct", "ct_pjt_budget", "ct_cost_month", "rs_labor", "rp_batch_run", "rp_pjt_daily", "rp_early_warning"}


def test_14_tables(app):
    from pms.db import Base

    got = {t for t in Base.metadata.tables if t.startswith(("ct_", "rs_", "rp_"))}
    assert got == CT_TABLES | RS_TABLES | RP_TABLES  # 06 6.1절: ct 3 + rs 1 + rp 10
    assert len(got) == 14 and len(PHASE1) == 7  # 1차 7개, 2차 7개


def test_6_columns_follow_design(app):
    from pms.db import Base

    t = Base.metadata.tables
    assert {"created_by", "created_at", "updated_by", "updated_at"} <= set(t["ct_cost_month"].c.keys())  # 6절 머리말
    assert not {"company_seq", "biz_unit_seq"} & set(t["ct_cost_month"].c.keys())  # PMS는 법인·사업단위 칸이 없다
    for name in ("pjt_seq", "ym", "budget_acct_seq", "budget_amt", "budget_degree", "appro_amt", "cost_amt", "is_confirmed", "confirmed_at",
                 "send_no", "if_request_id", "received_at"):
        assert name in t["ct_cost_month"].c, name
    for name in ("labor_seq", "work_date", "emp_no", "user_seq", "task_key", "task_seq", "erp_unit_no", "unit_seq", "dept_cd", "dept_seq",
                 "src_cd", "mh", "is_confirmed", "confirmed_at", "send_seq", "sent_at", "if_request_id", "received_at"):
        assert name in t["rs_labor"].c, name
    assert len(t["rp_pjt_daily"].c) == 4 + 48  # 설계서 6.4절 표의 컬럼 48개 + 공통 4개
    # 코드 칸은 sy_code를 가리키고, 다른 모듈의 칸에는 외래 키가 없다
    assert [f.target_fullname for f in t["rs_labor"].c.src_cd.foreign_keys] == ["sy_code.code_cd"]
    assert not t["rs_labor"].c.pjt_seq.foreign_keys and not t["rp_pjt_daily"].c.dept_seq.foreign_keys
    assert [f.target_fullname for f in t["ct_cost_month"].c.budget_acct_seq.foreign_keys] == ["ct_budget_acct.budget_acct_seq"]


# ---------------------------------------------------------------- 3.1 코드


def test_3_1_majors_and_values(db):
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("6%")))}
        assert sorted(majors) == ["6001", "6002", "6003", "6004", "6005", "6006", "6007", "6008", "6009", "6010", "6011"]
        assert all(m.owner_doc == "06" and m.fixed_yn and m.system_yn for m in majors.values())

        def names(major):
            return [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.code_cd))]

        assert names("6001") == ["호기 납기 위험", "납기 임박 미결 NCR", "자재가 작업 시작을 막음", "Over-run 미조치", "GR 블로커", "예산 초과"]
        assert names("6002") == ["상", "중", "하"] and names("6003") == ["발생중", "해소"]
        assert names("6004") == ["실행중", "완료", "실패"] and names("6005") == ["정기", "수동"]
        assert names("6006") == ["성능", "일정", "비용", "수익", "산출물"] and names("6007") == ["녹", "황", "적", "판정 불가"]
        assert names("6008") == ["여유", "적정", "주의", "과부하"] and names("6009") == ["작성중", "제출"]
        assert names("6010") == ["금주 실적", "차주 계획", "지연 위험"] and names("6011") == ["인적자원실적", "MES 노무실적"]
        assert code("6001", "호기 납기 위험") == "6001001" and code("6011", "MES 노무실적") == "6011002"
        assert code_name("6002001") == "상"


# ---------------------------------------------------------------- 3.2 설정


def test_3_2_config_keys(db):
    with db() as s:
        rows = {r.config_key: r for r in s.scalars(select(SyConfig).where(SyConfig.owner_doc == "06"))}
        assert set(rows) == {"RP_BATCH_TIME", "RP_KEEP_YEARS", "CT_LOW_BAL_RATE", "RP_EW_NCR_DAYS", "RP_EW_CATCHUP_DAYS", "RP_EW_HIGH_OVER_DAYS",
                             "RP_EW_HIGH_LEFT_DAYS", "RP_EW_GATE_DAYS", "RP_DASH_WARN_ROWS", "RP_LOAD_STD_RATE", "RP_LOAD_BANDS"}
        got = {k: r.value_text for k, r in rows.items()}
        assert got["RP_BATCH_TIME"] == "06:30" and rows["RP_BATCH_TIME"].value_type == "시각"
        assert got["RP_KEEP_YEARS"] == "3" and got["CT_LOW_BAL_RATE"] == "10" and got["RP_EW_NCR_DAYS"] == "30"
        assert got["RP_EW_CATCHUP_DAYS"] == "5" and got["RP_EW_HIGH_OVER_DAYS"] == "14" and got["RP_EW_HIGH_LEFT_DAYS"] == "30"
        assert got["RP_EW_GATE_DAYS"] == "14" and got["RP_DASH_WARN_ROWS"] == "5" and got["RP_LOAD_STD_RATE"] == "100"
        assert got["RP_LOAD_BANDS"] == "50,100,120"


def test_3_2_config_readable_by_01(db):
    from pms.modules.sy.services import config, config_list

    with db() as s:
        assert config("CT_LOW_BAL_RATE", session=s) == 10
        assert config("RP_BATCH_TIME", session=s) == time(6, 30)
        assert config_list("RP_LOAD_BANDS", session=s) == ["50", "100", "120"]


# ---------------------------------------------------------------- 3.3 알림 규칙


def test_3_3_rules(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "06"))}
        assert set(rules) == {"CT_LOW_BAL", "RP_EW_HIGH", "RP_WEEKLY"}  # 01 7.8절 표의 06 줄
        assert [r.phase for r in rules.values()] == [1, 1, 2]
        assert rules["RP_WEEKLY"].use_yn is False and rules["CT_LOW_BAL"].use_yn and rules["RP_EW_HIGH"].use_yn
        assert code_name(rules["RP_WEEKLY"].timing_cd) == "주간" and code_name(rules["CT_LOW_BAL"].timing_cd) == "즉시"
        assert all(r.extractor is None for r in rules.values())  # 부르는 쪽이 nt_put을 직접 부른다
        assert "{acct_name}" in rules["CT_LOW_BAL"].line_tpl and "{message}" in rules["RP_EW_HIGH"].line_tpl
        dup = s.execute(select(NtRule.rule_cd, func.count()).group_by(NtRule.rule_cd).having(func.count() > 1)).all()
        assert dup == []


# ---------------------------------------------------------------- 3.5 배치 등록


def test_3_5_jobs(db):
    with db() as s:
        snap = s.scalars(select(SyJob).where(SyJob.task_name == "rp_daily_snapshot")).all()
        assert len(snap) == 1 and snap[0].owner_doc == "06" and snap[0].run_time == time(6, 30)  # 01 seed가 넣은 한 줄을 다시 넣지 않았다
        load = s.scalars(select(SyJob).where(SyJob.task_name == "rp_load_calc")).one()
        assert load.use_yn is False and load.prereq_tasks == "rp_daily_snapshot" and load.owner_doc == "06"
        weekly = s.scalars(select(SyJob).where(SyJob.task_name == "rp_weekly_remind")).one()
        assert weekly.use_yn is False and weekly.run_weekday == 5 and weekly.run_time == time(8, 0)  # 금요일 08:00
        assert s.scalar(select(func.count()).select_from(SyJob).where(SyJob.owner_doc == "06")) == 3


def test_3_4_no_budget_acct_seed(db):
    """3.4절 예산과목은 ERP에서 받는 것이라 seed하지 않는다."""
    with db() as s:
        assert s.scalar(select(func.count()).select_from(CtBudgetAcct)) == 0


# ---------------------------------------------------------------- 유일 색인


def _acct(s, cd="DIRECT-MAT"):
    a = CtBudgetAcct(erp_acct_cd=cd, acct_name="직접재료비", group_cd="MAT", group_name="재료비", sort_no=1, last_recv_at=datetime(2027, 1, 18))
    s.add(a)
    s.flush()
    return a


def _cost(acct, ym="202612", pjt=9100):
    return CtCostMonth(pjt_seq=pjt, ym=ym, budget_acct_seq=acct.budget_acct_seq, budget_amt=1000, budget_degree="01", appro_amt=0,
                       cost_amt=0, is_confirmed=True, send_no=1, received_at=datetime(2027, 1, 18))


def test_6_2_unique_keys(db):
    with db() as s:
        a = _acct(s)
        s.add(_cost(a))
        s.add(_cost(a, ym="202701"))  # 연월이 다르면 따로 둔다
        s.flush()
        s.add(_cost(a))  # 같은 (프로젝트, 연월, 과목)
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        _acct(s, "DUP-1")
        s.add(CtBudgetAcct(erp_acct_cd="DUP-1", acct_name="x", group_cd="g", group_name="g", sort_no=2, last_recv_at=datetime(2027, 1, 18)))
        with pytest.raises(IntegrityError):  # `erp_acct_cd` 유일
            s.flush()
        s.rollback()
    with db() as s:
        a = _acct(s, "BUD-1")
        s.add(CtPjtBudget(pjt_seq=9101, budget_acct_seq=a.budget_acct_seq, budget_amt=1, budget_degree="01", src_send_no=1))
        s.flush()
        s.add(CtPjtBudget(pjt_seq=9101, budget_acct_seq=a.budget_acct_seq, budget_amt=2, budget_degree="01", src_send_no=2))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def _labor(**kw):
    base = dict(pjt_seq=9200, work_date=date(2027, 1, 5), emp_no="E1", task_key=EMPTY_TASK_KEY, dept_cd="D1", src_cd=code("6011", "MES 노무실적"),
                mh=8, is_confirmed=False, sent_at=datetime(2027, 1, 6), received_at=datetime(2027, 1, 6))
    base.update(kw)
    return RsLabor(**base)


def test_6_3_labor_unique_key(db):
    with db() as s:
        s.add(_labor())
        s.add(_labor(emp_no="E2"))
        s.add(_labor(task_key="11111111-1111-1111-1111-111111111111"))
        s.add(_labor(src_cd=code("6011", "인적자원실적")))  # 원천이 다르면 다른 행
        s.flush()
        s.add(_labor())  # 같은 (프로젝트, 일자, 사원, 작업 키, 원천). 작업 키가 없으면 빈 GUID
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        row = _labor(pjt_seq=9201)
        s.add(row)
        s.flush()
        assert row.task_key == EMPTY_TASK_KEY and row.user_seq is None  # 작업 키 기본값, 사번을 못 찾으면 user_seq 비움


def _run(s, d=date(2027, 1, 18)):
    r = RpBatchRun(batch_name="rp_daily_snapshot", base_date=d, run_kind_cd=code("6005", "정기"), status_cd=code("6004", "완료"),
                   started_at=datetime(2027, 1, 18, 6, 30))
    s.add(r)
    s.flush()
    return r


def test_6_4_snapshot_unique_key(db):
    with db() as s:
        run = _run(s)

        def snap(pjt):
            return RpPjtDaily(base_date=date(2027, 1, 18), run_seq=run.run_seq, pjt_seq=pjt, sec_grade=code("1008", "대외비"),
                              status_cd=code("6004", "완료"))  # 02의 판정 상태 자리. 코드면 무엇이든 건다

        s.add(snap(1))
        s.add(snap(2))
        s.flush()
        row = s.scalars(select(RpPjtDaily).where(RpPjtDaily.pjt_seq == 1)).one()
        assert row.task_total == 0 and row.act_mh == 0 and row.has_provisional is False and row.pmo_user_seq is None  # 기본값
        s.add(snap(1))  # (base_date, pjt_seq) 유일
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
