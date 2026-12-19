"""LLM 게이트웨이(lg) 테이블 — AI 01 4.2~4.5절, 8절.

- `lg_switch`: 전체 차단 스위치(화면 값). 실제로 켜져 있는지는 `hub.toml`의 `lg.enabled`와 이 값이 **둘 다** 켬일 때다.
  파일에서 끄면 화면에서 켤 수 없다(파일이 더 센 쪽).
- `lg_breaker`: 회로 차단기(공급자마다 한 줄). 창 통계는 감사 기록 `LLM호출`에서 센다(결과 `성공`·`공급자실패`).
- `lg_quota`: 한도 사용량. 에이전트는 날짜(`D2026-12-19`), 직원은 시간(`H2026-12-19T07`) 단위로 센다.
- `lg_scope_pin`: 실행 범위의 사내 전용 표시(04 3.3절). `lg_model`: 사내 모델 반입 기록(04 6.3절).
- `lg_invest_turn`: 단계별 조사의 모델 호출 한 번에 한 줄(06 4절).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import CompanyMixin
from plant_common.db.types import Bit, Char, DT, Int, NStr, NText, Str

from ...db import Base


class LgSwitch(Base, CompanyMixin):
    __tablename__ = "lg_switch"
    switch_cd: Mapped[str] = mapped_column(Str(20), primary_key=True)  # "llm"
    enabled: Mapped[bool] = mapped_column(Bit, default=True)
    changed_by: Mapped[str | None] = mapped_column(Str(50))
    changed_at: Mapped[datetime | None] = mapped_column(DT)
    reason: Mapped[str | None] = mapped_column(NStr(200))


class LgBreaker(Base, CompanyMixin):
    __tablename__ = "lg_breaker"
    breaker_cd: Mapped[str] = mapped_column(Str(20), primary_key=True)  # 공급자 이름(stub·bedrock·local)
    state: Mapped[str] = mapped_column(NStr(6))  # 닫힘·열림·반닫힘
    changed_at: Mapped[datetime] = mapped_column(DT)
    open_until: Mapped[datetime | None] = mapped_column(DT)  # 열림이 끝나는 시각
    probe_at: Mapped[datetime | None] = mapped_column(DT)  # 반닫힘에서 시험 호출 하나를 집은 시각
    stats: Mapped[str | None] = mapped_column(NText)  # 마지막으로 본 창 통계(JSON)


class LgQuota(Base, CompanyMixin):
    __tablename__ = "lg_quota"
    __table_args__ = (UniqueConstraint("period", "subject_kind", "subject"),)
    quota_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    period: Mapped[str] = mapped_column(Str(20))  # D2026-12-19 · H2026-12-19T07
    subject_kind: Mapped[str] = mapped_column(Char(1))  # A 에이전트 · E 직원
    subject: Mapped[str] = mapped_column(Str(40))  # 에이전트 코드 · 사번
    calls: Mapped[int] = mapped_column(Int, default=0)
    in_tokens: Mapped[int] = mapped_column(Int, default=0)
    out_tokens: Mapped[int] = mapped_column(Int, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DT)


class LgScopePin(Base, CompanyMixin):
    """실행 범위의 사내 전용 표시(AI 04 3.3절). 대외비 본문을 넣은 사내 호출이 성공하면 남고, 그 뒤 같은 범위의 `llm.converse`는
    방식이 `external`이어도 사내로만 간다(사내를 쓸 수 없으면 409 `scope_local_only`). 수명은 자료 보관함과 같은 24시간."""

    __tablename__ = "lg_scope_pin"
    scope: Mapped[str] = mapped_column(Str(80), primary_key=True)  # tl_item.scope와 같은 꼴
    reason: Mapped[str] = mapped_column(NStr(200))
    model_cd: Mapped[str | None] = mapped_column(Str(32))
    event_seq: Mapped[int | None] = mapped_column(Int)  # 표시를 만든 감사 기록 `LLM호출`
    pinned_at: Mapped[datetime] = mapped_column(DT)
    expires_at: Mapped[datetime] = mapped_column(DT)


class LgModel(Base, CompanyMixin):
    """사내 모델 반입 기록(AI 04 4절, 6.3절). 상태: 심사중 → 승인 → (중지 ↔ 승인) → 폐기.
    `[lg.local] model_cd`의 기록이 `승인`이 아니면 게이트웨이는 사내 경로를 쓰지 않는다. 바뀔 때마다 감사 기록 `모델반입`."""

    __tablename__ = "lg_model"
    model_cd: Mapped[str] = mapped_column(Str(32), primary_key=True)  # 추론 서버의 alias와 같다
    source_repo: Mapped[str] = mapped_column(NStr(200))  # 공식 저장소(예 kakaocorp/kanana-2-3b-instruct)
    source_revision: Mapped[str] = mapped_column(Str(64))  # 커밋 해시
    upstream_files: Mapped[str] = mapped_column(NText)  # JSON [{name, size, hash_kind, expected, sha256, ok}]
    license_name: Mapped[str | None] = mapped_column(NStr(100))
    license_sha256: Mapped[str | None] = mapped_column(Char(64))
    license_note: Mapped[str | None] = mapped_column(NStr(1000))
    developer: Mapped[str | None] = mapped_column(NStr(100))
    developer_country: Mapped[str | None] = mapped_column(NStr(50))
    architecture: Mapped[str | None] = mapped_column(NStr(100))
    artifact_name: Mapped[str] = mapped_column(NStr(200))  # 추론 서버가 읽는 파일(변환 결과) 또는 원본 폴더
    artifact_sha256: Mapped[str] = mapped_column(Char(64))  # 파일이면 그 sha256, 폴더면 파일 목록(sha256sum 꼴)의 sha256
    artifact_bytes: Mapped[int] = mapped_column(BigInteger)
    converter: Mapped[str | None] = mapped_column(NStr(500))  # 변환 도구와 판, 명령(없으면 비움)
    eval: Mapped[str | None] = mapped_column(NText)  # 반입 시험 결과 JSON(4.2절)
    status: Mapped[str] = mapped_column(NStr(4))  # 심사중·승인·중지·폐기
    requested_by: Mapped[str] = mapped_column(Str(50))
    requested_at: Mapped[datetime] = mapped_column(DT)
    decided_by: Mapped[str | None] = mapped_column(Str(50))
    decided_at: Mapped[datetime | None] = mapped_column(DT)
    reason: Mapped[str | None] = mapped_column(NStr(500))


class LgInvestTurn(Base, CompanyMixin):
    """단계별 조사의 모델 호출(AI 06 4절). 대화 기록은 허브가 여기 보관하고 에이전트에게는 고른 조회와 결론만 준다.

    조회 결과의 글은 두지 않는다: 참조 ID만 두고, 부를 때마다 자료 보관함에서 꺼내 지금의 경로 규칙을 다시 적용한다."""

    __tablename__ = "lg_invest_turn"
    __table_args__ = (UniqueConstraint("scope", "turn_no"),)
    turn_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(Str(80))  # tl_item.scope와 같은 꼴(run:{에이전트}:{run_id})
    turn_no: Mapped[int] = mapped_column(Int)
    status: Mapped[str] = mapped_column(NStr(4))  # 진행·완료·실패
    provider: Mapped[str] = mapped_column(Str(20))
    model_id: Mapped[str] = mapped_column(Str(64))
    seed_enc: Mapped[str | None] = mapped_column(NText)  # 첫 자료: {refs, note(가린 뒤)}. HUB_ENC_KEY
    steps_enc: Mapped[str | None] = mapped_column(NText)  # 모델이 만든 단계 원본(받은 그대로 되돌려야 한다). HUB_ENC_KEY
    # JSON [{call_id, model_call_id, tool, args, why, status, refs, counts, error, message}]. 모델의 원래 id는 에이전트에게 주지 않는다
    calls: Mapped[str] = mapped_column(NText, default="[]")
    shown: Mapped[str] = mapped_column(NText, default="[]")  # 이 차례에 처음 보여 준 참조 ID(JSON). 결론의 근거는 이 안에서만
    conclusion: Mapped[str | None] = mapped_column(NText)  # 허브가 검사한 결론(JSON)
    in_tokens: Mapped[int] = mapped_column(Int, default=0)
    out_tokens: Mapped[int] = mapped_column(Int, default=0)
    error: Mapped[str | None] = mapped_column(Str(60))  # 실패 까닭(공급자 오류 종류)
    event_seq: Mapped[int | None] = mapped_column(Int)  # 감사 기록 `LLM호출`
    rev: Mapped[int] = mapped_column(Int, default=0)  # calls를 고칠 때마다 +1. 동시에 끝난 조회가 서로 덮지 않게 견준다
    created_at: Mapped[datetime] = mapped_column(DT)
    done_at: Mapped[datetime | None] = mapped_column(DT)


# 반입 기록 상태(04 4.1절). 게이트웨이 표(lg_breaker 상태처럼) 이름을 그대로 저장한다
MODEL_REVIEW, MODEL_APPROVED, MODEL_STOPPED, MODEL_RETIRED = "심사중", "승인", "중지", "폐기"
