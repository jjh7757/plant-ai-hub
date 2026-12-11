"""허브가 공용 패키지에 자기 테이블을 알려 준다(`plant_common.system.configure`). 본보기는 ERP `system.py`다."""

from __future__ import annotations

from plant_common.db import Binding, Database
from plant_common.mail import mailer_from_env, set_mailer
from plant_common.system import SystemConfig, configure

from .config import Settings
from .db import load_models

SYSTEMS = ("erp", "pms", "mes", "gw")
SYSTEM_PEER = {"erp": "ERP", "pms": "PMS", "mes": "MES", "gw": "그룹웨어"}

# 인터페이스 번호 → 상대 시스템(코드 1024 이름). 허브가 받는 IF-AI-21·23은 백업 서버, 22는 운영 수집기다.
# 허브가 보내는 IF-AI-01~03·11·12는 상대가 넷이라 번호로 정해지지 않는다: 공용 수신은 계정의 상대 시스템을 쓰고,
# 허브의 송신 기록(`tl/peers.py`)은 계정에서 상대 시스템을 직접 넣는다.
IF_PEER = {"IF-AI-21": "백업서버", "IF-AI-23": "백업서버", "IF-AI-22": "운영수집기"}


def peer_of_if(if_no: str) -> str:
    if if_no in IF_PEER:
        return IF_PEER[if_no]
    raise ValueError(f"상대시스템을 번호로 정할 수 없는 인터페이스: {if_no}(허브는 계정으로 상대를 정한다)")


def build_system(settings: Settings, database: Database | None = None) -> SystemConfig:
    load_models()
    if getattr(settings, "demo_today", ""):
        from datetime import date as _date

        from plant_common import clock

        clock.set_today(_date.fromisoformat(settings.demo_today))
    from .modules.ifm.models import IfAccount, IfLog, IfOutbox
    from .modules.sy.models import (
        SyCodeInitial, SyDataChangeLog, SyEnv, SyExtKeyRule, SyExtKeySeq, SyJob, SyJobRun, SyMinorCode,
    )

    db = database or Database(settings.database_url)
    cfg = SystemConfig(
        name="hub",
        database=db,
        secret_key=settings.secret_key,
        enc_key=settings.enc_key,
        bindings={
            "minor_code": Binding(SyMinorCode, code="minor_cd", major="major_cd", name="minor_name"),
            "env": Binding(SyEnv, key="env_key", value="env_value"),
            "ext_key_rule": Binding(SyExtKeyRule),
            "ext_key_seq": Binding(SyExtKeySeq),
            "code_initial": Binding(SyCodeInitial, kind="initial_kind"),
            "data_change_log": Binding(SyDataChangeLog),
            "outbox": Binding(IfOutbox),
            "if_log": Binding(IfLog, erp_result="hub_result", erp_detail="hub_detail"),
            "if_account": Binding(IfAccount),
            "job": Binding(SyJob),
            "job_run": Binding(SyJobRun, sys_result="hub_result", sys_detail="hub_detail"),
        },
        code_majors={
            "outbox_state": "1010",
            "direction": "1025",
            "peer_system": "1024",
            "job_kind": "1011",
            "work_result": "1028",
            "date_kind": "1017",
        },
        peer_of_if=peer_of_if,
        result_is_code=False,  # ERP처럼 처리결과를 이름(성공·경고·실패)으로 저장한다
        env_keys={
            "if_retry_max": "IF_RETRY_MAX",
            "if_retry_first_min": "IF_RETRY_FIRST_MIN",
            "if_sign_skew_sec": "IF_SIGN_SKEW_SEC",
            "if_secret_body_mode": "IF_SECRET_BODY_MODE",
            "if_max_body_bytes": "IF_MAX_BODY_BYTES",
        },
        extra={"settings": settings},
    )
    configure(cfg)
    set_mailer(mailer_from_env("HUB", settings.mail_log or None))
    return cfg
