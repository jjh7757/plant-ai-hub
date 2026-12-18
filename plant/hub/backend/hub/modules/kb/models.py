"""지식 검색(kb) 테이블 — AI 16 6절.

- `kb_release`: 자료 묶음(kb-pack) 하나가 한 줄. 상태 `대기`(실음) → `적용`(실은 사람과 다른 IT-OPS가 적용, 한 번에 하나) → `지난`.
  옛 ATT&CK 번호 → 새 번호(`redirects.json`)도 판에 함께 둔다.
- `kb_doc`: 카드 한 장이 한 줄. `text`는 모델에 보일 글(1,000자 이하), `index_text`는 찾기에만 쓰는 글이다.
  지난 판의 카드는 그 판을 쓴 조사 기록이 남아 있는 동안 지우지 않는다(지우는 작업은 두지 않았다).
- `kb_graph`·`kb_edge`(2단계, 5절): 묶음에 관계 파일이 있을 때만 판에 붙는다. `kb_graph`는 판 하나에 한 줄(카드 해시·관계 해시,
  기록 요소·완화책·짝 표 JSON), `kb_edge`는 관계 하나가 한 줄(`상위`·`탐지`·`완화`, 탐지가 거쳐 온 것은 `via` JSON).
  관계가 든 판의 `pack_hash` 칸은 카드 해시와 관계 해시를 합친 판 식별값이다(`release.release_hash`). 관계가 없는 판은 지금처럼 카드 해시 그대로다.
- `kb_pair`: 묶음에 `pairs.json`((기법, 기록 요소) 단위 짝, `plant/tools/kb/eval/ROUND4.md`)이 있을 때만, 짝 하나가 한 줄.
  그 기법에서는 `kb_graph.mapping`의 기록 요소 단위 짝보다 앞선다. 옛 묶음(파일 없음)은 줄이 없다.
  `method`는 수집 방법 조건(`plant/tools/kb/eval/ROUND5.md`, 선택). 기록 요소 단위 짝의 것은 `kb_graph.mapping` JSON에 함께 있다.
- 뜻 검색의 `kb_vector`는 만들지 않았다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Index
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Char, DT, Int, NStr, NText, Str

from ...db import Base

ST_PENDING, ST_ACTIVE, ST_PAST = "대기", "적용", "지난"


class KbRelease(Base, CompanyMixin):
    __tablename__ = "kb_release"
    release_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64), unique=True)
    sources: Mapped[str] = mapped_column(NText)  # JSON [{key, name, version, license}]
    redirects: Mapped[str] = mapped_column(NText)  # JSON {옛 번호: 새 번호}
    card_count: Mapped[int] = mapped_column(Int)
    status: Mapped[str] = mapped_column(NStr(10), index=True)
    loaded_by: Mapped[str] = mapped_column(NStr(50))
    loaded_at: Mapped[datetime] = mapped_column(DT)
    applied_by: Mapped[str | None] = mapped_column(NStr(50))
    applied_at: Mapped[datetime | None] = mapped_column(DT)
    past_at: Mapped[datetime | None] = mapped_column(DT)


class KbDoc(Base, CompanyMixin):
    __tablename__ = "kb_doc"
    __table_args__ = (Index("ix_kb_doc_release_doc", "pack_hash", "doc_id", unique=True),)
    kb_doc_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64))  # 판
    doc_id: Mapped[str] = mapped_column(Str(100))  # 번호(T1110, ms-sql/…:03)
    area: Mapped[str] = mapped_column(NStr(10))  # 보안·운영
    title: Mapped[str] = mapped_column(NStr(500))
    text: Mapped[str] = mapped_column(NText)
    index_text: Mapped[str] = mapped_column(NText)
    source: Mapped[str] = mapped_column(Str(40))  # 원본 key(attack·ms-sql…)
    url: Mapped[str | None] = mapped_column(Str(500))
    license: Mapped[str | None] = mapped_column(NStr(100))


class KbGraph(Base, CompanyMixin):
    __tablename__ = "kb_graph"
    kb_graph_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64), unique=True)  # 판(kb_release.pack_hash)
    card_hash: Mapped[str] = mapped_column(Char(64))  # manifest의 pack_hash(카드·리다이렉트)
    graph_hash: Mapped[str] = mapped_column(Char(64))  # manifest.graph.graph_hash(관계 파일 넷)
    components: Mapped[str] = mapped_column(NText)  # JSON [{id, name, description, techniques}]
    mitigations: Mapped[str] = mapped_column(NText)  # JSON [{id, name}]
    mapping: Mapped[str] = mapped_column(NText)  # JSON [{id, name, record, note}] 짝 표(map.json)
    edge_count: Mapped[int] = mapped_column(Int)


class KbPair(Base, CompanyMixin):
    __tablename__ = "kb_pair"
    __table_args__ = (Index("ix_kb_pair_release", "pack_hash", "technique", "component", unique=True),)
    kb_pair_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64))  # 판
    technique: Mapped[str] = mapped_column(Str(100))  # 기법(T…)
    component: Mapped[str] = mapped_column(Str(100))  # 기록 요소(DC…)
    record: Mapped[str] = mapped_column(NStr(10))  # 우리 기록 종류(짝 표와 같은 값)
    note: Mapped[str] = mapped_column(NStr(300))  # 그 기법에서 어디까지 보이는지
    method: Mapped[str | None] = mapped_column(NStr(20))  # 수집 방법 조건(그 기록 종류를 이 방법으로 모을 때만). 없으면 NULL


class KbEdge(Base, CompanyMixin):
    __tablename__ = "kb_edge"
    __table_args__ = (Index("ix_kb_edge_release", "pack_hash"),)
    kb_edge_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    pack_hash: Mapped[str] = mapped_column(Char(64))  # 판
    src: Mapped[str] = mapped_column(Str(100))  # 출발(T…·M…)
    rel: Mapped[str] = mapped_column(NStr(10))  # 상위·탐지·완화
    dst: Mapped[str] = mapped_column(Str(100))  # 도착(T…·DC…)
    via: Mapped[str | None] = mapped_column(NText)  # 탐지가 거쳐 온 전략·분석·플랫폼·기록 이름(JSON)
