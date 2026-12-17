"""운영 자료(op) 테이블 — AI 02 4.1·4.2절."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import BigId, Bit, Code, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base


class OpBackupRun(Base, CompanyMixin):
    """IF-AI-21 백업 결과. 등급은 사내다. `kind = 앵커`면 `anchors`에 백업 구역이 보관한 앵커 목록이 있다(01 6.2절)."""

    __tablename__ = "op_backup_run"
    run_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(Str(64), unique=True)
    kind: Mapped[str] = mapped_column(Code)  # 1042
    target: Mapped[str] = mapped_column(Str(10))  # erp·pms·mes·gw·hub
    started_at: Mapped[datetime | None] = mapped_column(DT)
    ended_at: Mapped[datetime | None] = mapped_column(DT)
    result: Mapped[str] = mapped_column(Code)  # 1028
    size_bytes: Mapped[int | None] = mapped_column(BigId)
    file_count: Mapped[int | None] = mapped_column(Int)
    manifest_hash: Mapped[str | None] = mapped_column(Str(128))
    location: Mapped[str | None] = mapped_column(Code)  # 1043
    checks: Mapped[str | None] = mapped_column(NText)  # JSON {checksum: 통과·실패·안함, …}
    rto_sec: Mapped[int | None] = mapped_column(Int)
    anchors: Mapped[str | None] = mapped_column(NText)  # JSON [{anchor_seq, last_event_seq, hash}]
    message: Mapped[str | None] = mapped_column(NStr(1000))
    account_id: Mapped[str | None] = mapped_column(Str(50))
    received_at: Mapped[datetime] = mapped_column(DT)


class OpAlert(Base, CompanyMixin):
    """IF-AI-22 운영 경보·점검. `title`·`detail`은 외부에서 온 글일 수 있다(자유글, 주입 의심 검사 대상)."""

    __tablename__ = "op_alert"
    __table_args__ = (UniqueConstraint("source", "source_event_id"),)
    alert_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(Code)  # 1041
    source_event_id: Mapped[str] = mapped_column(NStr(100))
    severity: Mapped[str] = mapped_column(Code)  # 1040
    category: Mapped[str | None] = mapped_column(NStr(50))
    title: Mapped[str | None] = mapped_column(NStr(300))
    detail: Mapped[str | None] = mapped_column(NText)
    asset: Mapped[str | None] = mapped_column(NStr(100))
    user_ref: Mapped[str | None] = mapped_column(NStr(100))  # 본문의 `user`
    occurred_at: Mapped[datetime | None] = mapped_column(DT)
    metrics: Mapped[str | None] = mapped_column(NText)  # JSON
    grade: Mapped[int] = mapped_column(SmallInt, default=2)
    sample: Mapped[bool] = mapped_column(Bit, default=False)
    account_id: Mapped[str | None] = mapped_column(Str(50))
    received_at: Mapped[datetime] = mapped_column(DT)


class OpCheck(Base, CompanyMixin):
    """IF-AI-24 지금 상태. 점검마다 한 줄이고 보고가 올 때마다 통째로 바꾼다(이력은 `op_check_log`)."""

    __tablename__ = "op_check"
    __table_args__ = (UniqueConstraint("account_id", "check_id"),)
    op_check_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(Str(50))
    check_id: Mapped[str] = mapped_column(NStr(100))
    source: Mapped[str] = mapped_column(Code)  # 1041
    category: Mapped[str | None] = mapped_column(NStr(50))
    asset: Mapped[str | None] = mapped_column(NStr(100))
    level: Mapped[str] = mapped_column(NStr(10))  # 정상·하·중·상
    title: Mapped[str] = mapped_column(NStr(300))  # 로그에서 온 글이 섞일 수 있다(자유글)
    since: Mapped[datetime | None] = mapped_column(DT)  # 이상이 시작된 시각
    checked_at: Mapped[datetime] = mapped_column(DT)  # 받은 시각 - age_sec
    every_sec: Mapped[int] = mapped_column(Int)  # 점검 주기. 두 번 거르면 "수집 안 됨"
    metrics: Mapped[str | None] = mapped_column(NText)  # JSON


class OpCheckLog(Base, CompanyMixin):
    """점검을 한 번 돌릴 때마다 한 줄(모니터링 화면의 시간대별 상태와 그래프). `OP.CHECK.PURGE`가 오래된 것을 지운다."""

    __tablename__ = "op_check_log"
    log_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DT, index=True)  # 점검한 시각(op_check.checked_at)
    account_id: Mapped[str] = mapped_column(Str(50))
    check_id: Mapped[str] = mapped_column(NStr(100))
    asset: Mapped[str | None] = mapped_column(NStr(100))
    level: Mapped[str] = mapped_column(NStr(10))
    every_sec: Mapped[int] = mapped_column(Int)
    vals: Mapped[str | None] = mapped_column(NStr(500))  # JSON. 그래프에 쓰는 숫자만(LOG_KEYS)


class OpCheckReport(Base, CompanyMixin):
    """IF-AI-24를 마지막으로 받은 시각(계정마다 한 줄). 수집기 소식이 끊긴 것을 이것으로 안다."""

    __tablename__ = "op_check_report"
    account_id: Mapped[str] = mapped_column(Str(50), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DT)
    checks: Mapped[int] = mapped_column(Int)


RECORD_KEEP_HOURS = 48  # 기록 보관과 조회 범위(AI 06 2·3절). `OP.RECORD.PURGE`가 지운다


class OpRecord(Base, CompanyMixin):
    """IF-AI-25 수집기가 보낸 기록(통신·로그인·로그·변경·프로세스·반출). 등급은 사내(2), 출처는 자사(1)다(AI 06 2절).
    글 칸은 `^[\\w가-힣.:/@\\-]{1,100}$`만 받으므로 `body`(자유글)를 뺀 칸은 운영 칸이다."""

    __tablename__ = "op_record"
    __table_args__ = (UniqueConstraint("account_id", "source_id"), Index("ix_op_record_find", "kind", "host", "at"))
    record_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(Str(50))
    source_id: Mapped[str] = mapped_column(NStr(100))  # 계정 안에서 유일. 같은 것이 다시 오면 건너뛴다
    kind: Mapped[str] = mapped_column(NStr(10))  # 통신·로그인·로그·변경·프로세스·반출
    at: Mapped[datetime] = mapped_column(DT, index=True)  # 일어난 시각(프로세스는 본 시각)
    host: Mapped[str] = mapped_column(NStr(100))
    src: Mapped[str | None] = mapped_column(NStr(100))
    src_name: Mapped[str | None] = mapped_column(NStr(100))
    dst: Mapped[str | None] = mapped_column(NStr(100))
    dst_name: Mapped[str | None] = mapped_column(NStr(100))
    port: Mapped[int | None] = mapped_column(Int)
    action: Mapped[str | None] = mapped_column(NStr(100))
    user_ref: Mapped[str | None] = mapped_column(NStr(100))  # 본문의 `user`
    service: Mapped[str | None] = mapped_column(NStr(100))
    level: Mapped[str | None] = mapped_column(NStr(100))
    body: Mapped[str | None] = mapped_column(NStr(1000))  # 본문의 `text`. 자유글(주입 의심 검사·가림 대상)
    vals: Mapped[str | None] = mapped_column(NText)  # 본문의 `values`. JSON(500자 이내)
    received_at: Mapped[datetime] = mapped_column(DT)


class OpAlertNotice(Base, CompanyMixin):
    """심각도 상 경보의 즉시 알림 결과(02 4.5절). 경보마다 한 줄. 한 통으로 묶인 경보는 `mailed_at`이 같다."""

    __tablename__ = "op_alert_notice"
    alert_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_alert.alert_seq"), primary_key=True, autoincrement=False)
    noticed_at: Mapped[datetime] = mapped_column(DT)  # 화면 알림을 남긴 시각
    mailed_at: Mapped[datetime | None] = mapped_column(DT, index=True)
    result: Mapped[str] = mapped_column(NStr(20))  # 대기·발송·기록만·일부실패·실패·수신자없음


class OpInvestigation(Base, CompanyMixin):
    """경보 조사 건(AI 02 9절). 허브가 열고, 열려 있는 동안만 조사 에이전트가 도구를 쓴다. 결과는 한 번만 받는다."""

    __tablename__ = "op_investigation"
    inv_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(Str(64), unique=True)
    agent_cd: Mapped[str] = mapped_column(Str(40))
    status: Mapped[str] = mapped_column(NStr(10), index=True)  # 대기(아직 못 부름)·조사중·완료·실패
    tries: Mapped[int] = mapped_column(Int, default=0)  # 부르지 못한 횟수
    opened_at: Mapped[datetime] = mapped_column(DT, index=True)
    expires_at: Mapped[datetime] = mapped_column(DT)  # 이때까지만 도구·결과를 받는다
    done_at: Mapped[datetime | None] = mapped_column(DT)
    title: Mapped[str | None] = mapped_column(NStr(300))
    top_cause: Mapped[str | None] = mapped_column(NStr(100))
    causes: Mapped[str | None] = mapped_column(NText)  # JSON [{name, likelihood}]
    body: Mapped[str | None] = mapped_column(NText)  # JSON sections[] (가명 토큰 그대로)
    refs: Mapped[str | None] = mapped_column(NText)  # JSON
    model_used: Mapped[bool] = mapped_column(Bit, default=False)
    model_note: Mapped[str | None] = mapped_column(NText)
    recipients: Mapped[str | None] = mapped_column(NText)
    send_result: Mapped[str | None] = mapped_column(NStr(20))
    verdict: Mapped[str | None] = mapped_column(NStr(10))  # 사람의 판정: 맞음·다름·모름
    verdict_note: Mapped[str | None] = mapped_column(NStr(500))
    verdict_by: Mapped[str | None] = mapped_column(Str(50))
    verdict_at: Mapped[datetime | None] = mapped_column(DT)


class OpInvestigationAlert(Base, CompanyMixin):
    """어느 경보를 어느 조사 건에서 다뤘나. 경보는 한 번만 조사한다."""

    __tablename__ = "op_investigation_alert"
    alert_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_alert.alert_seq"), primary_key=True, autoincrement=False)
    inv_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_investigation.inv_seq"), index=True)


class OpDrill(Base, CompanyMixin):
    """화면에서 시작한 조사 체험 하나(AI 02 9.9절, `drill.py`)와 그 조사 건."""

    __tablename__ = "op_drill"
    drill_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    case_cd: Mapped[str] = mapped_column(NStr(50))  # plant/hub/demo/drills/{case_cd}.json
    inv_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_investigation.inv_seq"), unique=True)
    started_by: Mapped[str] = mapped_column(Str(50))
    started_at: Mapped[datetime] = mapped_column(DT)
    started_epoch: Mapped[int] = mapped_column(BigId, index=True)  # 옮기지 않은 실제 시각(초). 24시간 횟수를 이것으로 센다


# 실행기가 고칠 수 있는 칸(SQL Server 열 단위 GRANT UPDATE). 바꾸면 cli.MSSQL_PERMISSIONS도 같이 바뀐다
ACTION_EXEC_COLUMNS = ("state", "started_at", "done_at", "exec_code", "exec_message")


class OpAction(Base, CompanyMixin):
    """조사 화면에서 사람이 누른 조치 하나(AI 02 9.8절, `actions.py`). 허브 서버가 남기고 승인 실행기가 실행한다. 되돌리기도 한 줄이다."""

    __tablename__ = "op_action"
    action_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    inv_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_investigation.inv_seq"), index=True)
    kind: Mapped[str] = mapped_column(NStr(10))  # 주소차단·서버분리·계정잠금·서비스재시작·설정복구·로그백업·파일정리
    op: Mapped[str] = mapped_column(NStr(4))  # 적용·해제
    target: Mapped[str] = mapped_column(Str(64))  # IPv4 주소, 원격 접속 계정, 서비스 이름, DB 이름, 폴더 이름
    minutes: Mapped[int | None] = mapped_column(Int)  # 차단·분리만. 지나면 방화벽이 스스로 푼다
    state: Mapped[str] = mapped_column(NStr(10), index=True)  # 대기·실행중·성공·실패
    requested_by: Mapped[str] = mapped_column(Str(50))
    requested_at: Mapped[datetime] = mapped_column(DT)
    started_at: Mapped[datetime | None] = mapped_column(DT)
    done_at: Mapped[datetime | None] = mapped_column(DT)
    exec_code: Mapped[str | None] = mapped_column(Str(40))
    exec_message: Mapped[str | None] = mapped_column(NStr(300))  # 실패 이유, 성공이면 조치 서버가 준 한 문장(없으면 빈 글)


class OpInvestigationArchive(Base, CompanyMixin):
    """다른 곳(개발 PC의 실습망)에서 실제로 조사한 기록을 옮겨 실은 것(AI 02 9.7절). 조사 건(`op_investigation`)마다 한 줄이 붙을 수 있다.
    상세 화면 자료(`view`)를 통째로 보관했다가 그대로 돌려준다. 가명 토큰이 이미 풀린 글이라 `reveal_sections`를 거치지 않는다."""

    __tablename__ = "op_investigation_archive"
    inv_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_investigation.inv_seq"), primary_key=True, autoincrement=False)
    view: Mapped[str] = mapped_column(NText)  # JSON {sections, shown, model_note, recipients, alerts, evidence, turns, turn_items}
    source: Mapped[str] = mapped_column(NStr(300))  # 어디서 어떻게 조사한 기록인지
    note: Mapped[str | None] = mapped_column(NStr(500))
    case_cd: Mapped[str] = mapped_column(NStr(50))
    captured_at: Mapped[datetime] = mapped_column(DT)  # 실습망에서 뽑은 시각
    loaded_at: Mapped[datetime] = mapped_column(DT)  # 이 허브에 실은 시각


class OpWork(Base, CompanyMixin):
    """승인된 작업(AI 17 2절, `works.py`). 사람이 화면에서 등록하고 **다른 사람이** 승인한 점검·훈련·배포. 조사 결론이 "승인된 작업이었다"고 할 때
    허브가 경보의 시각·서버와 맞춰 보는 유일한 근거다. 승인한 뒤에는 고치지 않고, 취소해도 지우지 않는다(SQL Server는 `hub_app`의 DELETE를 막는다).
    작업 번호는 칸으로 두지 않고 `WK-{등록 연도}-{work_seq:04d}`로 만든다(번호를 따로 매기다 겹치는 일이 없게)."""

    __tablename__ = "op_work"
    work_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(NStr(4))  # 점검·훈련·배포·기타
    title: Mapped[str] = mapped_column(NStr(200))
    starts_at: Mapped[datetime] = mapped_column(DT, index=True)
    ends_at: Mapped[datetime] = mapped_column(DT, index=True)
    hosts: Mapped[str] = mapped_column(NStr(1400))  # JSON ["app", …] 1~20개, 소문자
    registered_by: Mapped[str] = mapped_column(Str(50))
    registered_at: Mapped[datetime] = mapped_column(DT)
    approved_by: Mapped[str | None] = mapped_column(Str(50))
    approved_at: Mapped[datetime | None] = mapped_column(DT)  # 허브가 찍는다(요청 본문에서 받지 않는다)
    canceled_by: Mapped[str | None] = mapped_column(Str(50))
    canceled_at: Mapped[datetime | None] = mapped_column(DT)
