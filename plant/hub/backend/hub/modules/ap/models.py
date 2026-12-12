"""승인(ap) 테이블 — AI 01 5절, 8절.

`ap_request` 한 줄이 승인 건 하나다. 상태(코드 1050)는 다음처럼 간다(01 5.1절).

```
요청됨 ─승인─▶ 승인 ─(실행기)─▶ 실행중 ─▶ 실행됨 / 실행실패
   ├─반려  ├─만료(2시간, AP.EXPIRE)  └─취소(요청자, 또는 승인 직전 재조회에서 "이미 해결")
```

- 허브 서버(`hub_app`)는 요청·승인·반려·만료·취소와 결과 알림(`notified_at`)을 쓴다.
- 승인 실행기(`hub_exec`)는 `승인` → `실행중` → `실행됨`·`실행실패`와 실행 칸(`exec_*`)만 쓴다. SQL Server에서는 그 칸에만
  UPDATE 권한이 있다(`hub/cli.py`의 `MSSQL_PERMISSIONS`).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Code, DT, Int, NStr, NText, SmallInt, Str

from ...db import Base

# 실행기가 고칠 수 있는 칸(SQL Server 열 단위 GRANT UPDATE). 바꾸면 cli.MSSQL_PERMISSIONS도 같이 바뀐다
EXEC_COLUMNS = ("state", "exec_started_at", "exec_at", "exec_http_status", "exec_code", "exec_result")


class ApRequest(Base, CompanyMixin):
    __tablename__ = "ap_request"
    __table_args__ = (Index("ix_ap_request_state", "state"), Index("ix_ap_request_target", "target_emp_no", "system"))
    ap_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    approval_no: Mapped[str] = mapped_column(Str(20), unique=True)  # A-YYYYMMDD-NNN (채번 규칙 AP_NO)
    kind: Mapped[str] = mapped_column(Code)  # 1051 계정잠금해제·비밀번호재설정
    system: Mapped[str] = mapped_column(Str(10))  # erp·pms·mes·gw
    target_emp_no: Mapped[str] = mapped_column(Str(20))  # 대상 = 요청자 본인(허브가 채운다)
    # 요청자·대화(01 5.1절)
    requester_user_seq: Mapped[int] = mapped_column(Int)
    requester_emp_no: Mapped[str] = mapped_column(Str(20))
    conversation_seq: Mapped[int] = mapped_column(Int, index=True)
    turn_seq: Mapped[int] = mapped_column(Int)  # 제안이 달린 에이전트 턴
    agent_cd: Mapped[str] = mapped_column(Str(40))
    mfa_confirmed_at: Mapped[datetime] = mapped_column(DT)  # 직원 메일 인증번호 확인 시각
    # 근거: 요청 시점의 계정 상태(IF-AI-02 운영 칸만)와 ERP 재직 여부
    evidence: Mapped[str | None] = mapped_column(NText)  # JSON
    employment: Mapped[str | None] = mapped_column(NStr(10))
    # 에이전트 의견(참고용, 판단 근거가 아니다)
    agent_note: Mapped[str | None] = mapped_column(NStr(300))
    agent_template: Mapped[str | None] = mapped_column(Str(30))
    state: Mapped[str] = mapped_column(Code)  # 1050
    requested_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT)
    reminded_at: Mapped[datetime | None] = mapped_column(DT)  # 30분 넘은 대기를 IT-OPS에게 다시 알린 시각
    # 처리(승인·반려·만료·취소)
    approver_user_seq: Mapped[int | None] = mapped_column(Int)
    approver_emp_no: Mapped[str | None] = mapped_column(Str(20))
    approver_mfa_at: Mapped[datetime | None] = mapped_column(DT)
    decided_at: Mapped[datetime | None] = mapped_column(DT)
    decision_note: Mapped[str | None] = mapped_column(NStr(300))
    approve_check: Mapped[str | None] = mapped_column(NText)  # 승인 직전 재조회 결과(JSON, 운영 칸만)
    cancel_reason: Mapped[str | None] = mapped_column(NStr(100))
    # 실행(승인 실행기만 쓴다)
    exec_started_at: Mapped[datetime | None] = mapped_column(DT)
    exec_at: Mapped[datetime | None] = mapped_column(DT)
    exec_http_status: Mapped[int | None] = mapped_column(SmallInt)
    exec_code: Mapped[str | None] = mapped_column(Str(40))
    exec_result: Mapped[str | None] = mapped_column(NText)  # JSON: 시스템 응답(상태 전후·방법·가린 주소) 또는 실패 사유
    # 결과 알림(요청자 화면 알림·메일·에이전트 /event·대화의 허브 턴). 작업 AP.NOTIFY가 쓴다
    notified_at: Mapped[datetime | None] = mapped_column(DT)
