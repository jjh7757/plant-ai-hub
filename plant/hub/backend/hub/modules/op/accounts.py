"""퇴직자 계정 대조(AI 26 1.2절): 예약 작업 `OP.ACCOUNTS`(매일 06:30)가 부른다.

ERP 원본(허브의 `sy_emp`)에서 퇴직한 사람의 계정이 업무 시스템(ERP·PMS·MES·그룹웨어)에 아직 살아 있는지 IF-AI-04로 묻고,
살아 있으면 경보로 알린다. 허브는 알리기만 하고 계정을 멈추지 않는다.

- 대상: `sy_emp`의 재직구분이 `퇴직`이고, ERP에서 바뀐 시각(`src_changed_at`)이 `retired_grace_hours`보다 오래되고 `retired_lookback_days` 안인 사람.
  유예는 연동 통지(매일 02:00대)와 사원 동기화(05:30)가 한 번씩 돌 시간이다.
- 업무 시스템은 허브 읽기 계정(`hub-to-{sys}`)으로 `tl/peers.py`를 거쳐 부른다(`POST /if/v1/{sys}/ai/accounts/retired`, 200명씩).
  받는 쪽은 사번이 퇴직자인지 모른다. 퇴직 여부는 허브가 정한다.
- 판정: 계정이 있고(`exists`) 상태가 `중지`가 아니면 이상이다(`잠김`도 이상).
- 경보는 22번의 상태형이다(`watch.last_levels`·`watch._add`를 그대로 쓴다). 점검 ID `hub:retired:<시스템>:<사번>`,
  정상 → 이상이면 `상` 한 건, 계정이 멈추거나 사라지면 `정보`(복구) 한 건. `user_ref`에 사번만 두고 이름은 싣지 않는다.
  조사 건은 열지 않는다(`investigate._pending`이 `hub:` 출처를 뺀다).
- 한 시스템을 읽지 못하면 그 시스템의 판정은 이번에 건너뛰고(이전 상태 유지) `hub:retired:<시스템>:read`를 `중`으로 알린다. 다음에 읽히면 복구한다.
- 이상이던 사람이 재직으로 돌아오거나 동기화본에서 사라졌으면(그리고 시스템을 읽었으면) 이상이 풀린 것으로 본다.
  단지 조회 기간(`retired_lookback_days`)을 넘겨 대상에서 빠진 것은 풀린 것으로 보지 않고 그대로 둔다.
- 설정은 `hub.toml`의 `[op.accounts]`(파일로만 바꾼다, 어기면 허브가 뜨지 않는다).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration.ai_read import parse_time

from ...system import SYSTEMS
from ..sy.models import SyEmp
from ..tl import peers
from . import watch
from .monitor import MID, OK, SYSTEM_LABELS

IF_NO = "IF-AI-04"
CHUNK = 200  # IF-AI-04가 한 번에 받는 사번 수의 상한
RETIRED = "퇴직"
PREFIX = f"{watch.PREFIX}retired:"
DEFAULTS: dict[str, Any] = {"enabled": True, "systems": list(SYSTEMS), "retired_grace_hours": 30, "retired_lookback_days": 365}


class AccountsConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [op.accounts] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class AccountsConfig:
    enabled: bool = True
    systems: tuple[str, ...] = SYSTEMS
    retired_grace_hours: int = 30
    retired_lookback_days: int = 365


def parse(raw: Any) -> AccountsConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise AccountsConfigError("[op.accounts]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise AccountsConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    if not isinstance(r["enabled"], bool):
        raise AccountsConfigError("enabled는 true 또는 false입니다.")
    sy = r["systems"]
    if not isinstance(sy, list) or not sy or not all(isinstance(x, str) and x in SYSTEMS for x in sy) or len(set(sy)) != len(sy):
        raise AccountsConfigError(f"systems는 겹치지 않는 시스템 이름({', '.join(SYSTEMS)})의 목록이며 비울 수 없습니다. 끄려면 enabled = false로 하십시오.")
    g, d = r["retired_grace_hours"], r["retired_lookback_days"]
    if isinstance(g, bool) or not isinstance(g, int) or not 1 <= g <= 720:
        raise AccountsConfigError("retired_grace_hours는 1~720 사이의 정수(시간)입니다.")
    if isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 3650:
        raise AccountsConfigError("retired_lookback_days는 1~3650 사이의 정수(일)입니다.")
    return AccountsConfig(r["enabled"], tuple(sy), g, d)


def from_settings(settings: Any) -> AccountsConfig:
    op = (getattr(settings, "toml", None) or {}).get("op")
    return parse(op.get("accounts") if isinstance(op, dict) else None)


_override: AccountsConfig | None = None


def set_override(c: AccountsConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> AccountsConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_op_accounts_config", None)
    if isinstance(cached, AccountsConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._op_accounts_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> AccountsConfig:
    """허브가 뜰 때 `[op.accounts]`를 검사한다. 규칙에 맞지 않으면 `AccountsConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._op_accounts_config = c
    except AttributeError:
        pass
    return c


# ---------------------------------------------------------------- 대상과 조회
def targets(s: Session, now: datetime, c: AccountsConfig) -> dict[str, datetime]:
    """사번 → ERP에서 바뀐 시각. 퇴직이고, 유예보다 오래되고, 조회 기간 안인 사람."""
    cd = code("2003", RETIRED, session=s)
    rows = s.execute(select(SyEmp.emp_no, SyEmp.src_changed_at).where(
        SyEmp.work_status == cd, SyEmp.src_changed_at.is_not(None),
        SyEmp.src_changed_at <= now - timedelta(hours=c.retired_grace_hours),
        SyEmp.src_changed_at >= now - timedelta(days=c.retired_lookback_days)).order_by(SyEmp.emp_no))
    return {no: at for no, at in rows}


class ReadFailed(Exception):
    pass


def ask(s: Session, system: str, emp_nos: list[str]) -> dict[str, dict]:
    """한 시스템에 IF-AI-04로 묻는다(200명씩). 사번 → 응답 줄. 한 번이라도 실패하면 `ReadFailed`."""
    out: dict[str, dict] = {}
    for i in range(0, len(emp_nos), CHUNK):
        chunk = emp_nos[i:i + CHUNK]
        try:
            resp = peers.call(s, peers.read_account_id(system), IF_NO, "POST", f"/if/v1/{system}/ai/accounts/retired",
                              payload={"emp_nos": chunk}, if_key=f"{system}:{i // CHUNK + 1}")
        except peers.PeerUnavailable as e:
            raise ReadFailed(e.reason) from None
        if not resp.ok or not isinstance(resp.body, dict) or not isinstance(resp.body.get("items"), list):
            why = resp.error if resp.status is None else f"HTTP {resp.status}"
            raise ReadFailed(f"{IF_NO} 실패({why})")
        for row in resp.body["items"]:
            if isinstance(row, dict) and row.get("emp_no") in chunk:
                out[row["emp_no"]] = row
    return out


# ---------------------------------------------------------------- 판정
def _label(system: str) -> str:
    return SYSTEM_LABELS.get(system, system)


def _login_after(row: dict, changed: datetime) -> bool:
    try:
        t = parse_time(row.get("last_login_at"), "last_login_at")
    except Exception:  # noqa: BLE001
        return False
    return t is not None and t > changed


def _alive(row: dict) -> bool:
    return bool(row.get("exists")) and row.get("status") != "중지"


def account_finding(system: str, emp_no: str, changed: datetime, row: dict) -> watch.Finding:
    bad = _alive(row)
    status = row.get("status") or "알 수 없음"
    detail = (f"사번 {emp_no}은(는) ERP에서 {watch._hhmm(changed)}에 퇴직 처리됐는데 {_label(system)} 계정의 상태가 `{status}`입니다. "
              "퇴직자 계정은 중지여야 합니다(잠김은 풀면 다시 쓸 수 있어 이상으로 봅니다). 연동 통지가 실패했거나 받는 쪽이 처리하지 못했는지 확인하고, "
              "해당 시스템 관리자가 계정을 중지해 주십시오. 허브는 계정을 멈추지 않습니다.")
    if bad and _login_after(row, changed):
        detail += f" 퇴직 처리 뒤 로그인 기록이 있습니다(마지막 로그인 {row.get('last_login_at')})."
    return watch.Finding(
        f"{PREFIX}{system}:{emp_no}", bad, f"퇴직자 계정이 {_label(system)}에 아직 사용 가능합니다",
        f"퇴직자 계정이 {_label(system)}에서 멈췄습니다 (복구)", detail, asset=system,
        metrics={"system": system, "emp_no": emp_no, "status": status, "retired_at": changed.isoformat(timespec="seconds"),
                 "last_login_at": row.get("last_login_at"), "login_after_retire": bad and _login_after(row, changed)},
        user_ref=emp_no)


def read_finding(system: str, bad: bool, reason: str = "") -> watch.Finding:
    return watch.Finding(
        f"{PREFIX}{system}:read", bad, f"{_label(system)}의 퇴직자 계정 상태를 읽지 못했습니다",
        f"{_label(system)}의 퇴직자 계정 상태를 다시 읽고 있습니다 (복구)",
        f"{_label(system)}에 IF-AI-04로 물었지만 답을 받지 못했습니다({reason[:200]}). 이번 판정은 건너뛰고 이전 상태를 그대로 두었습니다. "
        "연동 계정(hub-to-" + system + ")의 키·상대주소·허용 인터페이스와 그 시스템이 떠 있는지 확인해 주십시오.",
        asset=system, metrics={"system": system}, level=MID)


def run(s: Session, now: datetime | None = None, c: AccountsConfig | None = None) -> dict:
    """한 번 대조한다. {checked, opened, recovered, failed, skipped}."""
    c = c or current()
    now = now or clock.now()
    if not c.enabled:
        return {"checked": 0, "opened": 0, "recovered": 0, "failed": 0, "skipped": True}
    tg = targets(s, now, c)
    prior = watch.last_levels(s)
    opened = recovered = failed = checked = 0

    def apply(f: watch.Finding) -> None:
        nonlocal opened, recovered
        before = prior.get(f.check_id, (OK, None))
        was_bad = before[0] != OK
        if f.bad and not was_bad:
            watch._add(s, f, True, before[1], now)
            opened += 1
        elif not f.bad and was_bad:
            watch._add(s, f, False, before[1], now, before[0])
            recovered += 1

    for system in c.systems:
        rows: dict[str, dict] | None = None
        if tg:
            try:
                rows = ask(s, system, list(tg))
            except ReadFailed as e:
                failed += 1
                apply(read_finding(system, True, str(e)))
                continue  # 이 시스템의 판정은 건너뛰고 이전 상태를 둔다
        apply(read_finding(system, False))
        seen = set()
        for emp_no, changed in tg.items():
            row = (rows or {}).get(emp_no)
            if row is None:
                continue  # 답에 없는 사번은 판정하지 않는다
            f = account_finding(system, emp_no, changed, row)
            seen.add(f.check_id)
            checked += 1
            apply(f)
        # 이상으로 남아 있는데 이번 대상에 없는 사람: 재직으로 돌아왔거나 동기화본에서 사라졌으면 풀린 것으로 본다
        head = f"{PREFIX}{system}:"
        for cid, (level, title) in prior.items():
            if not cid.startswith(head) or level == OK or cid in seen or cid.endswith(":read"):
                continue
            emp_no = cid[len(head):]
            if emp_no in tg:
                continue
            e = s.get(SyEmp, emp_no)
            if e is None or code_name(e.work_status) != RETIRED:
                apply(watch.Finding(cid, False, title or cid, None, "", asset=system, user_ref=emp_no))
    s.flush()
    return {"checked": checked, "opened": opened, "recovered": recovered, "failed": failed, "skipped": False}
