"""ERP가 공용 패키지에 자기 테이블을 알려 준다(`plant_common.system.configure`)."""

from __future__ import annotations

from plant_common.db import Binding, Database
from plant_common.mail import mailer_from_env, set_mailer
from plant_common.system import SystemConfig, configure

from .config import Settings
from .db import load_models

PEER_BY_PREFIX = {"IF-GW": "그룹웨어", "IF-PMS": "PMS", "IF-MES": "MES", "IF-AI": "허브"}  # IF-AI: AI 허브(AI 02 1절)


def peer_of_if(if_no: str) -> str:
    for prefix, name in PEER_BY_PREFIX.items():
        if if_no.startswith(prefix + "-"):
            return name
    raise ValueError(f"상대시스템을 알 수 없는 인터페이스: {if_no}")


def build_system(settings: Settings, database: Database | None = None) -> SystemConfig:
    load_models()
    if getattr(settings, "demo_today", ""):
        # 시연 기준일(시나리오 1절, 2027-01-18)로 "오늘"을 옮긴다. 시연 seed의 날짜와 화면의 오늘이 맞물린다.
        from datetime import date as _date

        from plant_common import clock

        clock.set_today(_date.fromisoformat(settings.demo_today))
    from .modules.da import models as da  # noqa: F401
    from .modules.ifm.models import IfAccount, IfLog, IfOutbox
    from .modules.sy.models import (
        SyAttachFile, SyAttachGroup, SyCodeInitial, SyDataChangeLog, SyEnv, SyExtKeyRule, SyExtKeySeq, SyJob,
        SyJobRun, SyMinorCode,
    )

    db = database or Database(settings.database_url)
    cfg = SystemConfig(
        name="erp",
        database=db,
        secret_key=settings.secret_key,
        enc_key=settings.enc_key,
        attach_dir=settings.attach_dir,
        bindings={
            "minor_code": Binding(SyMinorCode, code="minor_cd", major="major_cd", name="minor_name"),
            "env": Binding(SyEnv, key="env_key", value="env_value"),
            "ext_key_rule": Binding(SyExtKeyRule),
            "ext_key_seq": Binding(SyExtKeySeq),
            "code_initial": Binding(SyCodeInitial, kind="initial_kind"),
            "data_change_log": Binding(SyDataChangeLog),
            "outbox": Binding(IfOutbox),
            "if_log": Binding(IfLog),
            "if_account": Binding(IfAccount),
            "job": Binding(SyJob),
            "job_run": Binding(SyJobRun, sys_result="erp_result", sys_detail="erp_detail"),
            "attach_group": Binding(SyAttachGroup),
            "attach_file": Binding(SyAttachFile),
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
        result_is_code=False,  # ERP는 처리결과를 이름(성공·경고·실패, varchar(4))으로 저장한다(6.9절)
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
    set_mailer(mailer_from_env("ERP", settings.mail_log))
    return cfg
