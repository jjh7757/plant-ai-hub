"""PMS가 공용 패키지에 자기 테이블을 알려 준다(`plant_common.system.configure`).

바인딩은 공용 기능의 **논리 칸 이름**을 PMS 칸 이름에 대응시킨다. 이름이 같은 칸은 적지 않아도 된다.

| 바인딩 | 논리 → PMS |
|---|---|
| `minor_code` → `sy_code` | code=`code_cd`, major=`major_cd`, name=`code_name`, sort_order=`sort_no` |
| `env` → `sy_config` | key=`config_key`, value=`value_text` |
| `outbox` → `if_outbox` | direction=`direction_cd`, state=`state_cd`, sec_grade=`sec_grade_cd` (`peer_system`은 칸이 없어 건너뛴다) |
| `if_log` → `if_log` | direction=`direction_cd`, agent_result/detail=`peer_result_cd`/`peer_detail`, erp_result/detail=`pms_result_cd`/`pms_detail` |
| `if_account` → `if_account` | peer_system=`peer_system_cd`, direction=`direction_cd` |
| `job` → `sy_job` | job_kind=`job_kind_cd` |
| `job_run` → `sy_job_run` | run_kind=`run_kind_cd`, agent_*=`peer_*`, sys_result/detail=`pms_result_cd`/`pms_detail` (`elapsed_sec` 칸은 없다) |

공용 이름 `agent_*`는 "상대 쪽(서명·형식 검증, 송신 때 상대 응답)", `erp_*`/`sys_*`는 "이 시스템이 업무를 반영한 결과"다.
5.11절: 받은 호출은 상대 결과 = 서명·형식 검증, PMS 결과 = 받는 처리의 반영 결과.
`data_change_log`, `ext_key_rule`, `attach_*`, `code_initial` 바인딩은 주지 않는다(PMS는 채번·첨부·변경 로그 공용 기능을 쓰지 않는다. 구현 안내 3절).
"""

from __future__ import annotations

from plant_common.db import Binding, Database
from plant_common.mail import mailer_from_env, set_mailer
from plant_common.system import SystemConfig, configure

from .config import Settings
from .db import load_models


def peer_of_if(if_no: str) -> str:
    """PMS의 연동 상대는 ERP와 AI 허브다(코드 1201). IF-AI-*는 허브(AI 02 1절)."""
    if if_no.startswith("IF-PMS-"):
        return "ERP"
    if if_no.startswith("IF-AI-"):
        return "허브"
    raise ValueError(f"상대시스템을 알 수 없는 인터페이스: {if_no}")


def is_secret_grade(grade) -> bool:
    """등급 값이 대외비 이상인가. PMS의 등급은 코드(1008)이고, 연동 본문에서 읽은 정수 수준이 오면 3 이상으로 본다."""
    if isinstance(grade, int) and not isinstance(grade, bool):
        return grade >= 3
    from .modules.sy.services import grade_level

    return grade_level(grade) >= 3


def grade_of_level(level: int) -> str | None:
    """연동 본문의 등급 수준(정수) → 등급 코드(1008, 숫자값이 그 수준인 코드). 1 미만은 등급 없음, 4를 넘으면 가장 높은 등급."""
    if level < 1:
        return None
    from sqlalchemy import select

    from plant_common.db import current_session

    from .modules.sy.models import SyCode

    rows = current_session().execute(select(SyCode.code_cd, SyCode.num_val).where(SyCode.major_cd == "1008")).all()
    by_level = {int(n or 0): cd for cd, n in rows}
    return by_level.get(min(level, max(by_level, default=level)))


def build_system(settings: Settings, database: Database | None = None) -> SystemConfig:
    load_models()
    if getattr(settings, "demo_today", ""):
        # 시연 기준일(시나리오 1절, 2027-01-18)로 "오늘"을 옮긴다. 시연 seed의 날짜(고정)와 화면의 오늘이 맞물린다. ERP·MES와 같은 장치다.
        from datetime import date as _date

        from plant_common import clock

        clock.set_today(_date.fromisoformat(settings.demo_today))
    from .modules.sy.models import IfAccount, IfLog, IfOutbox, SyCode, SyConfig, SyJob, SyJobRun
    from .modules.sy.services import grade_level, reset_grade_cache

    db = database or Database(settings.database_url)
    reset_grade_cache()
    cfg = SystemConfig(
        name="pms",
        database=db,
        secret_key=settings.secret_key,
        enc_key=settings.enc_key,
        bindings={
            "minor_code": Binding(SyCode, code="code_cd", major="major_cd", name="code_name", sort_order="sort_no"),
            "env": Binding(SyConfig, key="config_key", value="value_text"),
            "outbox": Binding(IfOutbox, direction="direction_cd", state="state_cd", sec_grade="sec_grade_cd"),
            "if_log": Binding(IfLog, direction="direction_cd", agent_result="peer_result_cd", agent_detail="peer_detail",
                              erp_result="pms_result_cd", erp_detail="pms_detail"),
            "if_account": Binding(IfAccount, peer_system="peer_system_cd", direction="direction_cd"),
            "job": Binding(SyJob, job_kind="job_kind_cd"),
            "job_run": Binding(SyJobRun, run_kind="run_kind_cd", agent_result="peer_result_cd",
                               agent_detail="peer_detail", sys_result="pms_result_cd", sys_detail="pms_detail"),
        },
        code_majors={
            "outbox_state": "1203",
            "direction": "1202",
            "peer_system": "1201",
            "job_kind": "1204",
            "work_result": "1205",
            "run_kind": "1206",
        },
        peer_of_if=peer_of_if,
        result_is_code=True,  # PMS는 처리결과를 코드값(1205)으로 저장한다(6.6·6.8절)
        # 등급은 코드값(1008)이다. 대외비 이상 = 숫자값 3 이상(3.2절). 비교는 코드가 아니라 숫자값으로 한다.
        is_secret=is_secret_grade,
        grade_of_level=grade_of_level,
        env_keys={
            "if_retry_max": "01.if.retry_max",
            # PMS 설정은 초 단위다(`01.if.retry_first_sec`). 공용의 분 단위 키 `if_retry_first_min`은 주지 않는다.
            "if_retry_first_sec": "01.if.retry_first_sec",
            "if_sign_skew_sec": "01.if.clock_skew_sec",
            "if_secret_body_mode": "01.if.body_log_mode",
        },
        extra={"settings": settings},
    )
    configure(cfg)
    # `PMS_SMTP_HOST`가 있으면 그 SMTP(사내 메일 중계)로 보내고, 없으면 지금처럼 기록만 한다(ERP·허브와 같은 공용 메일러)
    set_mailer(mailer_from_env("PMS", settings.mail_log))
    return cfg
