"""시스템 설정: 시스템이 시작할 때 한 번 `configure()`로 넘긴다.

공용 기능은 이 설정을 통해서만 시스템의 테이블에 닿는다. 넘기지 않은 바인딩의 기능은 쓸 수 없다
(예: PMS가 `ext_key_rule`을 넘기지 않으면 `next_no()`가 오류를 낸다).

바인딩 이름과 쓰는 기능:

| 바인딩 | 논리 칸 | 쓰는 기능 |
|---|---|---|
| `minor_code` | code, major, name, sort_order, use_yn | `codes.code()` |
| `ext_key_rule` | rule_seq, rule_cd, auto_yn, pattern, date_kind, serial_len, init_c, init_d, init_e | `numbering.next_no()` |
| `ext_key_seq` | rule_seq, stem, unit_key, last_serial, updated_at | 〃 |
| `code_initial` | kind, ref_seq, initial | 〃 |
| `env` | key, value | `settings.env_value()` |
| `data_change_log` | table_name, row_key, work_kind, changes, worker_user_seq, program_seq, created_at, (actor_kind, actor_label) | `audit` |
| `outbox` | outbox_seq, direction, if_no, peer_system, if_key, src_table, src_seq, payload, sec_grade, state, hold_reason, try_count, next_try_at, last_try_at, done_at, last_error, job_run_seq, created_at, created_by | `integration.outbox` |
| `if_log` | direction, if_no, peer_system, if_key, request_id, account_id, outbox_seq, job_run_seq, started_at, ended_at, elapsed_ms, http_status, agent_result, agent_detail, erp_result, erp_detail, warn_detail, body, body_is_summary, client_ip, created_at | `integration` |
| `if_account` | account_id, peer_system, direction, key_hash, key_enc, prev_key_enc, prev_valid_until, key_hint, base_url, allowed_if, valid_from, valid_to, use_yn, last_used_at, issued_by, issued_at | `integration` |
| `job` / `job_run` | 6.9절의 칸 | `jobs` |
| `attach_group` / `attach_file` | 6.10절의 칸 | `attach` |
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .db.binding import Binding


@dataclass
class SystemConfig:
    name: str  # "erp" | "pms" | "mes" | "gw"
    database: Any  # plant_common.db.Database
    secret_key: str
    bindings: dict[str, Binding] = field(default_factory=dict)
    # 공용 기능이 쓰는 코드 묶음의 대분류: 논리 이름 → 대분류 4자리
    code_majors: dict[str, str] = field(default_factory=dict)
    # 인터페이스 번호 → 상대시스템 이름(코드 이름). 예 "IF-GW-01" → "그룹웨어"
    peer_of_if: Callable[[str], str] | None = None
    # 처리결과 칸이 코드값(char(7))이면 True, 이름(varchar(4) "성공")이면 False
    result_is_code: bool = False
    # 등급 값이 대외비 이상인지 (기록 본문을 요약할지)
    is_secret: Callable[[Any], bool] = lambda g: (g or 0) >= 3
    # 연동 본문에서 읽은 등급 수준(정수 1 공개 ~ 4 통제기술)을 이 시스템이 저장하는 등급 값으로 바꾼다.
    # 등급을 코드로 저장하는 시스템(PMS·MES·그룹웨어)이 준다. `is_secret`은 수준(정수)과 저장 값을 모두 받아야 한다.
    grade_of_level: Callable[[int], Any] = lambda n: n
    # 환경설정 키 (연동 재시도 등). 시스템마다 키 이름이 다르면 바꾼다.
    # 첫 재시도 간격이 초 단위인 시스템은 `if_retry_first_min` 대신 `if_retry_first_sec`을 넣는다(PMS).
    env_keys: dict[str, str] = field(
        default_factory=lambda: {
            "if_retry_max": "IF_RETRY_MAX",
            "if_retry_first_min": "IF_RETRY_FIRST_MIN",
            "if_sign_skew_sec": "IF_SIGN_SKEW_SEC",
            "if_secret_body_mode": "IF_SECRET_BODY_MODE",
        }
    )
    # 첨부 파일을 두는 폴더
    attach_dir: str | None = None
    # 연동 서명 키를 암호화하는 키(DB 밖, 환경 변수에서 온다)
    enc_key: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def b(self, name: str) -> Binding:
        try:
            return self.bindings[name]
        except KeyError:
            raise RuntimeError(f"시스템 '{self.name}'이 바인딩 '{name}'을 넘기지 않았습니다.") from None

    def has(self, name: str) -> bool:
        return name in self.bindings

    def major(self, logical: str) -> str:
        try:
            return self.code_majors[logical]
        except KeyError:
            raise RuntimeError(f"코드 묶음 '{logical}'의 대분류가 설정되지 않았습니다.") from None


_config: SystemConfig | None = None


def configure(cfg: SystemConfig) -> SystemConfig:
    global _config
    _config = cfg
    from . import codes

    codes.invalidate()
    return cfg


def cfg() -> SystemConfig:
    if _config is None:
        raise RuntimeError("plant_common.system.configure()가 아직 불리지 않았습니다.")
    return _config


def is_configured() -> bool:
    return _config is not None
