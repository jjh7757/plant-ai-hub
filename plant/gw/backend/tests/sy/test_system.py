"""`build_system`의 바인딩이 맞는지 최소 확인(01 6절 칸 이름과 공용 패키지 논리 칸). 틀리면 여기서 드러난다."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock, codes
from plant_common.codes import code, code_name
from plant_common.integration.iflog import write_if_log
from plant_common.integration.outbox import enqueue
from plant_common.numbering import next_no
from plant_common.settings import env_int, env_value, logical_env_int
from plant_common.system import cfg

from gw.modules.ifm.models import IfLog, IfOutbox
from gw.modules.sy.models import SyCode, SyCodeMajor, SyDataChangeLog, SyEnv, SyExtKeyRule, SyJob, SyJobRun
from gw.system import is_secret_grade, peer_of_if


def _add_codes(s, major: str, name: str, *names: str):
    s.add(SyCodeMajor(major_cd=major, major_name=name, code_owner="GW", owner_doc="01", is_fixed=True))
    for i, n in enumerate(names, 1):
        s.add(SyCode(code_cd=f"{major}{i:03d}", major_cd=major, code_name=n, sort_order=i))
    s.flush()
    codes.invalidate()


def test_code_lookup(app, db):  # 01 3.2: 코드 소분류를 이름으로 찾는다(minor_code 바인딩)
    with db() as s:
        _add_codes(s, "1508", "등급", "공개", "사내", "대외비", "통제기술")
        assert code("1508", "대외비") == "1508003"
        assert code_name("1508004") == "통제기술"
        assert is_secret_grade("1508003") and is_secret_grade("1508004")
        assert not is_secret_grade("1508002") and not is_secret_grade(None)
        assert is_secret_grade(3) and not is_secret_grade(2)


def test_peer_and_majors(app):  # 01 3.2, 9.3: 그룹웨어의 상대는 ERP 하나
    c = cfg()
    assert c.name == "gw"
    assert peer_of_if("IF-GW-01") == "ERP" and peer_of_if("IF-GW-05") == "ERP"
    with pytest.raises(ValueError):
        peer_of_if("IF-MES-01")
    assert c.major("outbox_state") == "1514" and c.major("direction") == "1515" and c.major("peer_system") == "1516"
    assert c.major("work_result") == "1517" and c.major("job_kind") == "1519" and c.major("run_kind") == "1520"
    assert c.result_is_code is True


def test_env_value_and_logical_keys(app, db):  # 01 3.4: 환경설정 키 이름이 `if.…`이다
    with db() as s:
        s.add(SyEnv(env_node="연동", env_key="if.retry_max", env_name="재시도 최대 횟수", value_type="number",
                    env_value="6", description="", owner_doc="01", sort_order=1))
        s.add(SyEnv(env_node="연동", env_key="if.sig_skew_sec", env_name="서명 허용 시각 차(초)", value_type="number",
                    env_value="120", description="", owner_doc="01", sort_order=2))
        s.flush()
        assert env_value("if.retry_max") == "6"
        assert env_int("if.retry_max", 1) == 6
        assert logical_env_int("if_retry_max", 99) == 6
        assert logical_env_int("if_sign_skew_sec", 300) == 120
        assert logical_env_int("if_retry_first_min", 1) == 1  # 행이 없으면 기본값
        assert env_value("없는.키", "x") == "x"


@pytest.mark.xfail(strict=True, raises=AttributeError,
                   reason="`sy_ext_key_seq`에 `unit_key`가 없어(6.5절) 공용 next_no가 못 읽는다. 다음 단계 gw/core.py가 감싼다")
def test_common_next_no_needs_wrapper(app, db):  # 01 7.10, 3.3
    with db() as s:
        s.add(SyExtKeyRule(rule_cd="EX_DRAFT_NO", rule_name="연동작성건번호", owner_doc="04", auto_yn=True,
                           pattern="EX(B)", date_kind="없음", serial_len=4, sample="EX0001"))
        s.flush()
        assert next_no("EX_DRAFT_NO", date(2026, 12, 9)) == "EX0001"


def test_numbering_rule_row_binding(app, db):  # 01 6.5: 규칙 칸(rule_cd·auto_yn·pattern·date_kind·serial_len)이 공용 논리 칸과 맞다
    with db() as s:
        s.add(SyExtKeyRule(rule_cd="AP_DOC_ID", rule_name="결재문서ID", owner_doc="03", auto_yn=False,
                           pattern="GW(A)-(B)", date_kind="YYYYMMDD", serial_len=6, sample="GW20261118-000007"))
        s.flush()
        assert next_no("AP_DOC_ID", date(2026, 12, 9)) is None  # 자동생성여부가 꺼진 규칙은 None(규칙 행을 읽었다)
        b = cfg().b("ext_key_rule")
        for logical in ("rule_cd", "rule_seq", "auto_yn", "pattern", "date_kind", "serial_len", "rule_name"):
            assert b.has(logical), logical
        assert not b.has("init_c") and not b.has("init_d") and not b.has("init_e")


def test_outbox_enqueue_and_if_log(app, db):  # 01 6.9, 7.13
    with db() as s:
        _add_codes(s, "1514", "연동상태", "대기", "처리중", "성공", "실패", "보류", "취소")
        _add_codes(s, "1515", "연동방향", "보냄", "받음")
        _add_codes(s, "1516", "상대시스템", "ERP")
        _add_codes(s, "1517", "업무처리결과", "성공", "경고", "실패")
        row = enqueue("IF-GW-03", "GW20261118-000007", {"event": "상신"}, src=("ap_doc", 1), sec_grade="1508002",
                      session=s)
        assert row.state == code("1514", "대기") and row.direction == code("1515", "보냄")
        assert row.if_no == "IF-GW-03" and row.src_table == "ap_doc" and row.sec_grade == "1508002"
        # 같은 연동 키의 새 건은 대기 중인 옛 건을 취소한다
        newer = enqueue("IF-GW-03", "GW20261118-000007", {"event": "승인"}, session=s)
        s.flush()
        old = s.get(IfOutbox, row.outbox_seq)
        assert old.state == code("1514", "취소") and newer.state == code("1514", "대기")
        # 연동 기록: 공용의 `erp_result`가 그룹웨어의 `gw_result`로 간다
        started = clock.now_ms()
        write_if_log(session=s, direction=code("1515", "보냄"), if_no="IF-GW-03", if_key="GW20261118-000007",
                     started_at=started, agent_result=code("1517", "성공"), erp_result=code("1517", "경고"),
                     erp_detail="상대 경고", http_status=200)
        log = s.scalars(select(IfLog)).one()
        assert log.agent_result == code("1517", "성공") and log.gw_result == code("1517", "경고")
        assert log.gw_detail == "상대 경고" and log.if_no == "IF-GW-03"


def test_data_change_log_records_marked_tables(app, db):  # 01 7.16: 변경 기록 바인딩(actor_user_seq)
    with db() as s:
        s.add(SyEnv(env_node="운영공통", env_key="sy.base_url", env_name="사이트 주소", value_type="text",
                    env_value="https://a", description="", owner_doc="01", sort_order=1))
        s.flush()
        e = s.scalars(select(SyEnv)).one()
        e.env_value = "https://b"
        s.flush()
        rows = s.scalars(select(SyDataChangeLog).order_by(SyDataChangeLog.log_seq)).all()
        assert [r.work_kind for r in rows] == ["추가", "수정"]
        assert all(r.table_name == "sy_env" for r in rows)
        assert rows[1].actor_kind == "시스템"


def test_job_binding(app, db):  # 01 6.5: 예약 작업·실행 칸(`gw_result`)과 공용 기능
    from plant_common import jobs

    with db() as s:
        _add_codes(s, "1517", "업무처리결과", "성공", "경고", "실패")
        _add_codes(s, "1519", "예약유형", "매일", "매주", "매월", "간격", "즉시", "수신")
        _add_codes(s, "1520", "실행구분", "예약", "수동")
        s.add(SyJob(job_name="시험 작업", task_name="TEST.GW.JOB", owner_doc="01", job_kind=code("1519", "간격"),
                    interval_min=10))
        s.flush()

    @jobs.job("TEST.GW.JOB")
    def _handler(ctx):
        return jobs.JobResult(processed=3)

    try:
        run_seq = jobs.run_task_now("TEST.GW.JOB", manual_by=None)
    finally:
        jobs.JOBS.pop("TEST.GW.JOB", None)
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.run_kind == code("1520", "예약")
        assert run.gw_result == code("1517", "성공") and run.processed_count == 3
