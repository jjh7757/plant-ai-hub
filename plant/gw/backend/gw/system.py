"""그룹웨어가 공용 패키지에 자기 테이블을 알려 준다(`plant_common.system.configure`).

바인딩 = 공용 기능의 논리 칸 이름 -> 그룹웨어 테이블·칸 이름(구현 안내 5절). 그룹웨어 테이블에 없는 논리 칸은 같은 이름의
칸이 없으면 공용 코드가 건너뛴다(`Binding.has()`).

공용 기능이 그룹웨어 설계와 맞지 않는 곳은 여기서 풀지 않고 다음 단계의 `gw/core.py`가 감싼다. 목록은 01 구현 보고서:
`next_no`(채번 현재값에 `unit_key`가 없고 `date_kind`가 글이며 `(P)`가 있다), 연동 계정 키 칸(받음은 `sig_key_enc`),
`@purge`(보관 기간 표), 환경설정 `secret` 값.
"""

from __future__ import annotations

from typing import Any

from plant_common.codes import code, code_name
from plant_common.db import Binding, Database
from plant_common.system import SystemConfig, configure

from .config import Settings
from .db import load_models

# 연동 번호 머리 -> 상대시스템 이름(1516). 그룹웨어의 상대는 ERP 하나다(IF-GW-01~05는 모두 ERP와 주고받는다).
PEER_BY_PREFIX = {"IF-GW": "ERP", "IF-AI": "허브"}  # IF-AI: AI 허브(AI 02 1절)

# 등급 1508의 `수준` 3 이상(대외비, 통제기술). 본문 기록을 요약할지 가른다(7.13절).
SECRET_GRADE_NAMES = {"대외비", "통제기술"}


def peer_of_if(if_no: str) -> str:
    for prefix, name in PEER_BY_PREFIX.items():
        if if_no.startswith(prefix + "-"):
            return name
    raise ValueError(f"상대시스템을 알 수 없는 인터페이스: {if_no}")


def is_secret_grade(grade: Any) -> bool:
    """등급 값이 대외비 이상인가. 그룹웨어의 등급은 코드(1508)이고, 정수 수준이 오면 3 이상으로 본다."""
    if grade is None or grade == "":
        return False
    if isinstance(grade, int):
        return grade >= 3
    return code_name(str(grade)) in SECRET_GRADE_NAMES


GRADE_NAME_OF_LEVEL = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}


def grade_of_level(level: int) -> str | None:
    """연동 본문의 등급 수준(정수) → 등급 코드(1508). 1 미만은 등급 없음, 4를 넘으면 가장 높은 등급."""
    if level < 1:
        return None
    return code("1508", GRADE_NAME_OF_LEVEL[min(level, 4)])


def build_system(settings: Settings, database: Database | None = None) -> SystemConfig:
    load_models()
    if getattr(settings, "demo_today", ""):
        # 시연 기준일(시나리오 1절, 2027-01-18)로 "오늘"을 옮긴다. 시연 seed의 날짜와 결재함·기한 표시가 맞물린다.
        from datetime import date as _date

        from plant_common import clock

        clock.set_today(_date.fromisoformat(settings.demo_today))
    from .modules.ifm.models import IfAccount, IfLog, IfOutbox
    from .modules.sy.models import (
        SyAttachFile, SyAttachGroup, SyCode, SyDataChangeLog, SyEnv, SyExtKeyRule, SyExtKeySeq, SyJob, SyJobRun,
    )

    db = database or Database(settings.database_url)
    cfg = SystemConfig(
        name="gw",
        database=db,
        secret_key=settings.secret_key,
        enc_key=settings.enc_key,
        attach_dir=settings.attach_dir,
        bindings={
            "minor_code": Binding(SyCode, code="code_cd", major="major_cd", name="code_name"),
            "env": Binding(SyEnv, key="env_key", value="env_value"),
            # 그룹웨어는 사업단위별 번호를 쓰지 않아 (C)~(E) 단위가 없다(3.3절) -> None.
            "ext_key_rule": Binding(SyExtKeyRule, init_c=None, init_d=None, init_e=None),
            # 채번 현재값에는 `unit_key`가 없다(6.5절). 공용 `next_no`가 그 칸을 읽으므로 그대로는 못 쓴다(보고).
            "ext_key_seq": Binding(SyExtKeySeq),
            # `code_initial`은 그룹웨어에 없다(바인딩하지 않음).
            "data_change_log": Binding(SyDataChangeLog, worker_user_seq="actor_user_seq"),
            # `seq_no`·`method`·`path`·`wait_prev_yn`·`request_id`·`held_rows`는 공용 `enqueue`가 채우지 않는다. 그룹웨어의 대기열은
            # `modules/ifm/outbound.py`의 `if_enqueue`·`dispatch_due`가 다룬다(이벤트 순번·순서 송신·결과 리스너).
            "outbox": Binding(IfOutbox),
            # 공용은 상대 쪽 결과를 `erp_result`·`erp_detail`로 부른다. 그룹웨어 테이블은 `gw_result`·`gw_detail`(6.9절)
            # (그룹웨어가 받은 호출의 반영 결과가 "GW 결과"다).
            "if_log": Binding(IfLog, erp_result="gw_result", erp_detail="gw_detail"),
            # 받음 계정의 서명 키는 `sig_key_enc`, 보냄 계정은 `key_enc`다(6.9절). 공용은 방향 구분 없이 `key_enc` 하나만 쓰므로
            # `key_enc`는 그대로 두고(보냄이 맞다) 옛 키 칸만 받음 쪽 이름으로 맞춘다. 바인딩으로 더 풀 수는 없다: 받음 계정의 발급·검증,
            # 키 상태(겹침·폐기·만료), 키 이력, 재확인은 `modules/ifm/keys.py`가, 받는 호출의 검증은 `modules/ifm/inbound.py`가 한다
            # (공용 `integration.accounts`·`inbound`는 그룹웨어 경로에서 쓰지 않는다). 보냄 계정 쪽 `key_enc`·`is_usable`은 공용도 맞게 돈다.
            "if_account": Binding(IfAccount, prev_key_enc="prev_sig_key_enc"),
            "job": Binding(SyJob),
            "job_run": Binding(SyJobRun, sys_result="gw_result", sys_detail="gw_detail"),
            "attach_group": Binding(SyAttachGroup),
            "attach_file": Binding(SyAttachFile),
        },
        # 공용 기능이 쓰는 코드 묶음의 대분류(01 3.2절)
        code_majors={
            "outbox_state": "1514",  # 연동상태
            "direction": "1515",  # 연동방향
            "peer_system": "1516",  # 상대시스템
            "work_result": "1517",  # 업무처리결과
            "job_kind": "1519",  # 예약유형
            "run_kind": "1520",  # 실행구분
        },
        peer_of_if=peer_of_if,
        result_is_code=True,  # `if_log`·`sy_job_run`의 처리결과는 코드 1517(6.5·6.9절)
        is_secret=is_secret_grade,
        grade_of_level=grade_of_level,
        # 환경설정 키(01 3.4절). 공용 논리 이름 -> 그룹웨어 키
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
