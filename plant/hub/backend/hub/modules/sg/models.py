"""시스템 그래프(sg) 테이블 — AI 10 5.3절.

- `sg_graph`: 판 하나가 한 줄. 본문(노드·엣지)은 JSON을 허브 암호화 키로 암호화해 한 칸에 둔다(표로 풀지 않는다).
  상태 `대기`(받음) → `적용`(사람이 적용, 한 번에 하나) → `지난`. 지난 판은 `[sg] keep_days_past`일 두고 지운다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Bit, Char, DT, Int, NStr, NText, Str

from ...db import Base

ST_PENDING, ST_ACTIVE, ST_PAST = "대기", "적용", "지난"


class SgGraph(Base, CompanyMixin):
    __tablename__ = "sg_graph"
    graph_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    graph_hash: Mapped[str] = mapped_column(Char(64), unique=True)
    schema_ver: Mapped[int] = mapped_column(Int)
    generated_at: Mapped[datetime] = mapped_column(DT)
    received_at: Mapped[datetime] = mapped_column(DT)
    demo: Mapped[bool] = mapped_column(Bit, default=False)  # 꾸민 망의 그래프(운영자의 약속, AI 10 5.1절)
    sources: Mapped[str] = mapped_column(NText)  # JSON [{name, sha256}]
    node_count: Mapped[int] = mapped_column(Int)
    edge_count: Mapped[int] = mapped_column(Int)
    body_enc: Mapped[str] = mapped_column(NText)  # {nodes, edges} JSON, HUB_ENC_KEY로 암호화
    status: Mapped[str] = mapped_column(NStr(10), index=True)
    account_id: Mapped[str | None] = mapped_column(Str(50))  # 보낸 계정
    applied_by: Mapped[str | None] = mapped_column(NStr(50))
    applied_at: Mapped[datetime | None] = mapped_column(DT)
    diff: Mapped[str | None] = mapped_column(NText)  # 적용 때의 앞 판과의 차이 요약 JSON
    past_at: Mapped[datetime | None] = mapped_column(DT)  # 지난 판이 된 시각(보관 기간의 시작)
