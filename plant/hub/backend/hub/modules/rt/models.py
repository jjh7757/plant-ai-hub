"""RT 선판독(rt) 테이블 — AI 09 4절.

- `rt_req`: IF-AI-26 요청 머리. (보낸 계정, 요청 ID)가 유일하다. 같은 요청 ID는 한 번만 판독한다.
- `rt_img`: 영상마다 한 줄. **영상 바이트는 어디에도 저장하지 않는다**(해시와 결과만). 처리 상태:
  `대기` → `판독중` → `완료` → `보냄`(또는 `보냄실패`). `판독중`은 `next_at`을 임대 기한으로 쓴다(허브가 죽어도 풀린다).
  `result`는 IF-AI-27에 실을 한 줄 JSON `{status, reason, film_score, marks, model_cd, threshold_cd, read_at}`.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Char, DT, Int, NStr, NText, Str

from ...db import Base

IMG_WAIT, IMG_READING, IMG_DONE, IMG_SENT, IMG_SEND_FAILED = "대기", "판독중", "완료", "보냄", "보냄실패"


class RtReq(Base, CompanyMixin):
    __tablename__ = "rt_req"
    __table_args__ = (UniqueConstraint("account_id", "request_id"),)
    req_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(Str(50))  # 보낸 계정(mes-to-hub)
    request_id: Mapped[str] = mapped_column(Str(40))
    insp_seq: Mapped[int] = mapped_column(Int)
    joint_seq: Mapped[int] = mapped_column(Int)
    joint_no: Mapped[str] = mapped_column(NStr(40))
    repair_rev: Mapped[int] = mapped_column(Int)
    stage: Mapped[str] = mapped_column(NStr(20))  # 이음 시점(MES 검사 시점 이름)
    received_at: Mapped[datetime] = mapped_column(DT)


class RtImg(Base, CompanyMixin):
    __tablename__ = "rt_img"
    __table_args__ = (UniqueConstraint("req_seq", "attach_seq"),)
    img_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    req_seq: Mapped[int] = mapped_column(Int, ForeignKey("rt_req.req_seq"), index=True)
    attach_seq: Mapped[int] = mapped_column(Int)
    sha256: Mapped[str] = mapped_column(Char(64))  # 요청 때 받은 값. 가져온 영상의 해시가 이것과 같아야 판독한다
    sec_grade: Mapped[int | None] = mapped_column(Int)
    data_origin: Mapped[int | None] = mapped_column(Int)
    status: Mapped[str] = mapped_column(NStr(4), index=True)
    result: Mapped[str | None] = mapped_column(NText)
    tries: Mapped[int] = mapped_column(Int, default=0)
    next_at: Mapped[datetime] = mapped_column(DT)
    last_error: Mapped[str | None] = mapped_column(NStr(200))  # 짧은 글. 내부 정보·키·영상 내용은 넣지 않는다
    sent_at: Mapped[datetime | None] = mapped_column(DT)
