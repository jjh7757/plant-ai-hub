"""운영 자료(op) 테이블 — AI 02 4.1·4.2절."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, UniqueConstraint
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


class OpAlertNotice(Base, CompanyMixin):
    """심각도 상 경보의 즉시 알림 결과(02 4.5절). 경보마다 한 줄. 한 통으로 묶인 경보는 `mailed_at`이 같다."""

    __tablename__ = "op_alert_notice"
    alert_seq: Mapped[int] = mapped_column(Int, ForeignKey("op_alert.alert_seq"), primary_key=True, autoincrement=False)
    noticed_at: Mapped[datetime] = mapped_column(DT)  # 화면 알림을 남긴 시각
    mailed_at: Mapped[datetime | None] = mapped_column(DT, index=True)
    result: Mapped[str] = mapped_column(NStr(20))  # 대기·발송·기록만·일부실패·실패·수신자없음
