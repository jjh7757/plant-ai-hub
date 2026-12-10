"""공용 패키지 시험용 가짜 시스템.

일부러 PMS처럼 칸 이름을 다르게 지었다(`state_cd`, `direction_cd`, `code_cd`, `config_key` …).
바인딩만 바꾸면 같은 공용 기능이 도는지 확인하기 위해서다.
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin, Binding, CompanyMixin, CreatedMixin, Database, make_base
from plant_common.db.types import (
    BigId, Bin, Bit, Char, Code, D, DT, Int, NStr, NText, Price, Qty, SmallInt, Str, TimeOfDay,
)
from plant_common.system import SystemConfig

Base = make_base()


class Code_(Base):
    __tablename__ = "sy_code"
    code_cd: Mapped[str] = mapped_column(Code, primary_key=True)
    major_cd: Mapped[str] = mapped_column(Char(4))
    code_name: Mapped[str] = mapped_column(NStr(50))
    sort_no: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)


class Config(Base):
    __tablename__ = "sy_config"
    config_key: Mapped[str] = mapped_column(Str(60), primary_key=True)
    value_text: Mapped[str | None] = mapped_column(NStr(500))


class Rule(Base):
    __tablename__ = "sy_ext_key_rule"
    rule_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    rule_cd: Mapped[str] = mapped_column(Str(30), unique=True)
    rule_name: Mapped[str | None] = mapped_column(NStr(50))
    auto_yn: Mapped[bool] = mapped_column(Bit, default=True)
    pattern: Mapped[str] = mapped_column(Str(50))
    date_kind: Mapped[str | None] = mapped_column(Code)
    serial_len: Mapped[int] = mapped_column(SmallInt)
    init_c: Mapped[str | None] = mapped_column(Code)
    init_d: Mapped[str | None] = mapped_column(Code)
    init_e: Mapped[str | None] = mapped_column(Code)


class RuleSeq(Base):
    __tablename__ = "sy_ext_key_seq"
    rule_seq: Mapped[int] = mapped_column(Int, primary_key=True)
    stem: Mapped[str] = mapped_column(Str(60), primary_key=True)
    unit_key: Mapped[str] = mapped_column(Str(50), primary_key=True)
    last_serial: Mapped[int] = mapped_column(Int)
    updated_at: Mapped[datetime | None] = mapped_column(DT)


class Initial(Base):
    __tablename__ = "sy_code_initial"
    initial_kind: Mapped[str] = mapped_column(Code, primary_key=True)
    ref_seq: Mapped[int] = mapped_column(Int, primary_key=True)
    initial: Mapped[str] = mapped_column(Str(5))


class ChangeLog(Base):
    __tablename__ = "sy_data_change_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    table_name: Mapped[str] = mapped_column(Str(50))
    row_key: Mapped[str] = mapped_column(NStr(100))
    work_kind: Mapped[str] = mapped_column(NStr(10))
    changes: Mapped[str | None] = mapped_column(NText)
    actor_user_seq: Mapped[int | None] = mapped_column(Int)
    program_seq: Mapped[int | None] = mapped_column(Int)
    created_at: Mapped[datetime | None] = mapped_column(DT)


class Outbox(Base, CreatedMixin):
    __tablename__ = "if_outbox"
    outbox_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction_cd: Mapped[str] = mapped_column(Code)
    if_no: Mapped[str] = mapped_column(Str(12))
    peer_cd: Mapped[str | None] = mapped_column(Code)
    if_key: Mapped[str] = mapped_column(NStr(100))
    src_table: Mapped[str | None] = mapped_column(Str(50))
    src_seq: Mapped[int | None] = mapped_column(Int)
    payload: Mapped[str | None] = mapped_column(NText)
    sec_grade: Mapped[int | None] = mapped_column(Int)
    state_cd: Mapped[str] = mapped_column(Code)
    hold_reason: Mapped[str | None] = mapped_column(NStr(200))
    hold_route: Mapped[str | None] = mapped_column(NStr(400))
    hold_account: Mapped[str | None] = mapped_column(Str(50))
    try_count: Mapped[int] = mapped_column(SmallInt, default=0)
    next_try_at: Mapped[datetime | None] = mapped_column(DT)
    last_try_at: Mapped[datetime | None] = mapped_column(DT)
    done_at: Mapped[datetime | None] = mapped_column(DT)
    last_error: Mapped[str | None] = mapped_column(NStr(1000))
    job_run_seq: Mapped[int | None] = mapped_column(Int)


class IfLog(Base, CreatedMixin):
    __tablename__ = "if_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    direction_cd: Mapped[str] = mapped_column(Code)
    if_no: Mapped[str] = mapped_column(Str(12))
    if_key: Mapped[str | None] = mapped_column(NStr(100))
    request_id: Mapped[str | None] = mapped_column(Char(36))
    account_id: Mapped[str | None] = mapped_column(Str(50))
    outbox_seq: Mapped[int | None] = mapped_column(Int)
    job_run_seq: Mapped[int | None] = mapped_column(Int)
    started_at: Mapped[datetime | None] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    elapsed_ms: Mapped[int | None] = mapped_column(Int)
    http_status: Mapped[int | None] = mapped_column(SmallInt)
    peer_result_cd: Mapped[str | None] = mapped_column(Code)
    peer_detail: Mapped[str | None] = mapped_column(NStr(1000))
    pms_result_cd: Mapped[str | None] = mapped_column(Code)
    pms_detail: Mapped[str | None] = mapped_column(NStr(1000))
    warn_detail: Mapped[str | None] = mapped_column(NStr(1000))
    body: Mapped[str | None] = mapped_column(NText)
    body_is_summary: Mapped[bool | None] = mapped_column(Bit)
    client_ip: Mapped[str | None] = mapped_column(Str(45))


class Account(Base):
    __tablename__ = "if_account"
    acct_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    peer_system_cd: Mapped[str] = mapped_column(Code)
    direction_cd: Mapped[str] = mapped_column(Code)
    account_id: Mapped[str] = mapped_column(Str(50), unique=True)
    key_hash: Mapped[str | None] = mapped_column(Str(200))
    key_enc: Mapped[bytes | None] = mapped_column(Bin(512))
    prev_key_enc: Mapped[bytes | None] = mapped_column(Bin(512))
    prev_valid_until: Mapped[datetime | None] = mapped_column(DT)
    key_hint: Mapped[str | None] = mapped_column(Char(4))
    base_url: Mapped[str | None] = mapped_column(Str(200))
    allowed_if: Mapped[str | None] = mapped_column(Str(200))
    valid_from: Mapped[date | None] = mapped_column(D)
    valid_to: Mapped[date | None] = mapped_column(D)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    issued_by: Mapped[int | None] = mapped_column(Int)
    issued_at: Mapped[datetime | None] = mapped_column(DT)
    last_used_at: Mapped[datetime | None] = mapped_column(DT)


class Job(Base):
    __tablename__ = "sy_job"
    job_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(NStr(50))
    task_name: Mapped[str] = mapped_column(Str(50), unique=True)
    job_kind_cd: Mapped[str] = mapped_column(Code)
    run_time: Mapped[time | None] = mapped_column(TimeOfDay)
    run_weekday: Mapped[int | None] = mapped_column(SmallInt)
    run_day: Mapped[int | None] = mapped_column(SmallInt)
    interval_min: Mapped[int | None] = mapped_column(Int)
    use_yn: Mapped[bool] = mapped_column(Bit, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DT)
    locked_until: Mapped[datetime | None] = mapped_column(DT)
    last_run_seq: Mapped[int | None] = mapped_column(Int)


class JobRun(Base):
    __tablename__ = "sy_job_run"
    run_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    job_seq: Mapped[int] = mapped_column(Int)
    run_kind_cd: Mapped[str | None] = mapped_column(Code)
    run_by: Mapped[int | None] = mapped_column(Int)
    base_date: Mapped[date | None] = mapped_column(D)
    started_at: Mapped[datetime | None] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    elapsed_sec: Mapped[int | None] = mapped_column(Int)
    peer_result_cd: Mapped[str | None] = mapped_column(Code)
    peer_detail: Mapped[str | None] = mapped_column(NStr(2000))
    pms_result_cd: Mapped[str | None] = mapped_column(Code)
    pms_detail: Mapped[str | None] = mapped_column(NStr(2000))
    processed_count: Mapped[int | None] = mapped_column(Int)
    warn_count: Mapped[int | None] = mapped_column(Int)
    error_count: Mapped[int | None] = mapped_column(Int)


class Widget(Base, CompanyMixin, AuditMixin):
    """업무 테이블 견본: 변경 이력 자동 기록 대상."""

    __tablename__ = "tw_widget"
    __change_log__ = True
    widget_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    widget_cd: Mapped[str] = mapped_column(Str(10), unique=True)
    widget_name: Mapped[str] = mapped_column(NStr(50))
    status: Mapped[str | None] = mapped_column(Code)
    qty: Mapped[object | None] = mapped_column(Qty)
    price: Mapped[object | None] = mapped_column(Price)
    amt: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(NStr(100))


class WidgetPart(Base, CompanyMixin, AuditMixin):
    __tablename__ = "tw_widget_part"
    widget_seq: Mapped[int] = mapped_column(Int, primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True)
    part_name: Mapped[str] = mapped_column(NStr(50))
    qty: Mapped[object | None] = mapped_column(Qty)


CODES = {
    "1201": ("상대시스템", ["ERP", "MES"]),
    "1202": ("연동방향", ["보냄", "받음"]),
    "1203": ("연동상태", ["대기", "처리중", "성공", "실패", "보류", "취소"]),
    "1204": ("예약유형", ["매일", "매주", "매월", "간격", "즉시", "수신"]),
    "1205": ("처리결과", ["성공", "경고", "실패"]),
    "1206": ("실행구분", ["예약", "수동"]),
    "1017": ("년월일구분", ["YYYYMMDD", "YYMMDD", "YYYYMM", "YYMM", "YYYY", "YY", "없음"]),
    "1016": ("이니셜관리단위", ["사업단위", "프로젝트유형"]),
    "1018": ("문서상태", ["작성", "확정"]),
}


def make_system(url: str = "sqlite://") -> SystemConfig:
    db = Database(url)
    return SystemConfig(
        name="toy",
        database=db,
        secret_key="toy-secret",
        enc_key="toy-enc-key",
        bindings={
            "minor_code": Binding(Code_, code="code_cd", major="major_cd", name="code_name", sort_order="sort_no"),
            "env": Binding(Config, key="config_key", value="value_text"),
            "ext_key_rule": Binding(Rule),
            "ext_key_seq": Binding(RuleSeq),
            "code_initial": Binding(Initial, kind="initial_kind"),
            "data_change_log": Binding(ChangeLog, worker_user_seq="actor_user_seq"),
            "outbox": Binding(Outbox, direction="direction_cd", state="state_cd", peer_system="peer_cd"),
            "if_log": Binding(IfLog, direction="direction_cd", agent_result="peer_result_cd",
                              agent_detail="peer_detail", erp_result="pms_result_cd", erp_detail="pms_detail",
                              peer_system=None),
            "if_account": Binding(Account, peer_system="peer_system_cd", direction="direction_cd"),
            "job": Binding(Job, job_kind="job_kind_cd"),
            "job_run": Binding(JobRun, run_kind="run_kind_cd", agent_result="peer_result_cd",
                               agent_detail="peer_detail", sys_result="pms_result_cd", sys_detail="pms_detail"),
        },
        code_majors={"outbox_state": "1203", "direction": "1202", "peer_system": "1201", "job_kind": "1204",
                     "work_result": "1205", "run_kind": "1206", "date_kind": "1017"},
        peer_of_if=lambda if_no: "ERP",
        result_is_code=True,
    )


def seed_codes(session) -> None:
    for major, (_name, names) in CODES.items():
        for i, n in enumerate(names, start=1):
            session.add(Code_(code_cd=f"{major}{i:03d}", major_cd=major, code_name=n, sort_no=i))
    session.flush()
