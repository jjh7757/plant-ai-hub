"""MES가 공용 패키지에 자기 테이블을 알려 준다(`plant_common.system.configure`).

바인딩 = 공용 기능의 논리 칸 이름 -> MES 테이블·칸 이름(구현 안내 5절). MES 테이블에 없는 논리 칸은 `None`으로 넘기거나
(공용 코드가 `Binding.has()`로 건너뛴다) 같은 이름의 칸이 없으면 자동으로 건너뛴다.

공용 기능이 MES 설계와 맞지 않는 곳은 여기서 풀지 않고 `mes/core.py`가 감싼다(다음 구현 단계). 목록은 01 구현 보고서.
"""

from __future__ import annotations

from typing import Any

from plant_common.codes import code, code_name
from plant_common.db import Binding, Database
from plant_common.system import SystemConfig, configure

from .config import Settings
from .db import load_models

# 연동 번호 머리 -> 상대시스템 이름(1518). MES의 상대는 ERP 하나다(IF-MES-01~09는 ERP와 주고받는다).
PEER_BY_PREFIX = {"IF-MES": "ERP", "IF-AI": "허브"}  # IF-AI: AI 허브(AI 02 1절)

# 등급 1511의 `수준` 3 이상(대외비, 통제기술). 본문 기록을 요약할지 가른다(7.13절).
SECRET_GRADE_NAMES = {"대외비", "통제기술"}


def peer_of_if(if_no: str) -> str:
    for prefix, name in PEER_BY_PREFIX.items():
        if if_no.startswith(prefix + "-"):
            return name
    raise ValueError(f"상대시스템을 알 수 없는 인터페이스: {if_no}")


def is_secret_grade(grade: Any) -> bool:
    """등급 값이 대외비 이상인가. MES의 등급은 코드(1511)이고, 정수 수준이 오면 3 이상으로 본다."""
    if grade is None or grade == "":
        return False
    if isinstance(grade, int):
        return grade >= 3
    name = code_name(str(grade))
    return name in SECRET_GRADE_NAMES


GRADE_NAME_OF_LEVEL = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}


def grade_of_level(level: int) -> str | None:
    """연동 본문의 등급 수준(정수) → 등급 코드(1511). 1 미만은 등급 없음, 4를 넘으면 가장 높은 등급."""
    if level < 1:
        return None
    return code("1511", GRADE_NAME_OF_LEVEL[min(level, 4)])


def build_system(settings: Settings, database: Database | None = None) -> SystemConfig:
    load_models()
    if getattr(settings, "demo_today", ""):
        # 시연 기준일(개요 10절, 2027-01-18)로 "오늘"을 옮긴다. 시연 seed의 날짜와 자격 만료·교정·조업 판정이 맞물린다.
        from datetime import date as _date

        from plant_common import clock

        clock.set_today(_date.fromisoformat(settings.demo_today))
    from .modules.ifm.models import IfAccount, IfLog, IfOutbox
    from .modules.sy.models import (
        SyAttachFile, SyAttachGroup, SyCode, SyDataChangeLog, SyEnv, SyExtKeyRule, SyExtKeySeq, SyJob, SyJobRun,
    )

    db = database or Database(settings.database_url)
    cfg = SystemConfig(
        name="mes",
        database=db,
        secret_key=settings.secret_key,
        enc_key=settings.enc_key,
        attach_dir=settings.attach_dir,
        bindings={
            "minor_code": Binding(SyCode, code="code_cd", major="major_cd", name="code_name"),
            "env": Binding(SyEnv, key="env_key", value="env_value"),
            # (C) 단위는 코드별이니셜이 아니라 공장 약호(`unit_c`)라 공용 `numbering`의 (C)(D)(E) 처리를 쓰지 않는다 -> None.
            "ext_key_rule": Binding(SyExtKeyRule, init_c=None, init_d=None, init_e=None),
            "ext_key_seq": Binding(SyExtKeySeq),
            # `code_initial`은 MES에 없다(바인딩하지 않음).
            "data_change_log": Binding(SyDataChangeLog, worker_user_seq="actor_user_seq"),
            "outbox": Binding(IfOutbox),
            # 공용은 상대 쪽 결과를 `erp_result`·`erp_detail`로 부른다. MES 테이블은 `mes_result`·`mes_detail`(6.9절)
            # (MES가 받은 호출의 반영 결과가 "MES 결과"다).
            "if_log": Binding(IfLog, erp_result="mes_result", erp_detail="mes_detail"),
            "if_account": Binding(IfAccount),
            "job": Binding(SyJob),
            "job_run": Binding(SyJobRun, sys_result="mes_result", sys_detail="mes_detail"),
            "attach_group": Binding(SyAttachGroup),
            "attach_file": Binding(SyAttachFile),
        },
        # 공용 기능이 쓰는 코드 묶음의 대분류(01 3.2절)
        code_majors={
            "outbox_state": "1516",  # 연동상태
            "direction": "1517",  # 연동방향
            "peer_system": "1518",  # 상대시스템
            "work_result": "1519",  # 업무처리결과
            "job_kind": "1520",  # 예약유형
            "run_kind": "1521",  # 실행구분
        },
        peer_of_if=peer_of_if,
        result_is_code=True,  # `if_log`·`sy_job_run`의 처리결과는 코드 1519(6.4·6.9절)
        is_secret=is_secret_grade,
        grade_of_level=grade_of_level,
        # 환경설정 키(01 3.4절). 공용 논리 이름 -> MES 키
        env_keys={
            "if_retry_max": "if.retry_max",
            "if_retry_first_min": "if.retry_first_min",
            "if_sign_skew_sec": "if.sig_skew_sec",
            "if_secret_body_mode": "if.body_log_mode",
        },
        extra={"settings": settings},
    )
    configure(cfg)
    return cfg
