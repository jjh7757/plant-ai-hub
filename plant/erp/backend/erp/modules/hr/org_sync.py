"""조직·사원 동기화 본문과 대기열 쌓기 (ERP 01 9.1~9.4절, 연동 계약 4.1·4.2·4.3절).

사업단위·부서·사원(외부직원 포함)을 저장하거나 발령이 반영될 때 `push_*`를 부른다. 원천 저장과 같은 트랜잭션에서
대기열(`if_outbox`)에 쌓을 뿐 바로 보내지 않는다(7.10절).

| 인터페이스 | 본문 | 대상 |
|---|---|---|
| IF-GW-01 | `{bundle, batch_kind, rows:[행]}` → `/if/v1/gw/org/{biz-units·depts·employees}` | 환경설정 `조직도연결관리`가 켜져 있고, 대상 사업단위(비우면 전체)에 든 것 |
| IF-PMS-01 | `{kind: diff·full, biz_units·depts·emps: [행]}` → `/if/v1/pms/org-sync` (PMS 7.6절) | 전부 |
| IF-MES-01 | `{bundle, batch_kind, rows:[행]}` → `/if/v1/mes/master/{biz-units·depts·employees}` | 생산 사업단위(`is_factory`)의 것 (9.4절) |

- 연동 키는 `{묶음}:{코드}`다. 같은 키의 아직 보내지 않은 옛 건은 `enqueue`가 취소한다.
- 코드값은 소분류코드와 이름을 함께 보낸다(`{code, name}`). 휴대전화는 보내지 않는다.
- 행마다 `changed_at`(원천 `updated_at`)을 싣는다. 지운 사원은 이미 보낸 적이 있을 때만 `deleted: true`로 보낸다.
- 입사 전 사원(부서·근무부서가 없고 재직구분이 비었다)은 보내지 않는다. 받는 쪽이 부서를 부모로 요구해 보류만 쌓이기 때문이다.
- `batch`는 즉시(저장·반영 때)·매일·전체(전체재전송). PMS는 즉시·매일을 `diff`, 전체를 `full`로 보낸다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration.outbox import enqueue
from plant_common.settings import env_bool, env_value

from ..da.models import DaBizUnit, DaCust, DaDept
from ..ifm.models import IfOutbox
from .models import HrEmp

GW, PMS, MES = "IF-GW-01", "IF-PMS-01", "IF-MES-01"
ALL_TARGETS = (GW, PMS, MES)
ENV_GW_USE = "SY_GW_ORG_SYNC"
ENV_GW_BU = "SY_GW_ORG_SYNC_BIZ_UNITS"
PMS_KEYS = {"biz-units": "biz_units", "depts": "depts", "employees": "emps"}


# ---------------------------------------------------------------- 공통

def cv(cd: str | None) -> dict | None:
    return {"code": cd, "name": code_name(cd)} if cd else None


def _at(obj: Any) -> str | None:
    t = getattr(obj, "updated_at", None)
    return t.isoformat() if t else None


def gw_enabled(s: Session) -> bool:
    return env_bool(ENV_GW_USE, True, session=s)


def gw_target_bu_cds(s: Session) -> set[str] | None:
    """`조직도연결관리`의 동기화 대상 사업단위(사업단위코드, 쉼표로 이은 값). 비우면 전체(None)."""
    v = env_value(ENV_GW_BU, None, session=s)
    if not v:
        return None
    out = {x.strip() for x in v.split(",") if x.strip()}
    return out or None


def was_sent(s: Session, if_no: str, if_key: str) -> bool:
    """그 연동 키로 쌓은 적이 있는가(취소된 건은 보내지 않았으니 뺀다)."""
    return s.scalar(select(func.count()).select_from(IfOutbox).where(
        IfOutbox.if_no == if_no, IfOutbox.if_key == if_key, IfOutbox.state != code("1010", "취소"))) > 0


def _last_sent_deleted(s: Session, if_no: str, if_key: str) -> bool:
    """그 연동 키로 마지막에 쌓은 건이 `deleted` 통지였는가(본문이 정리돼 알 수 없으면 아니라고 본다)."""
    import json

    last = s.scalars(select(IfOutbox).where(
        IfOutbox.if_no == if_no, IfOutbox.if_key == if_key, IfOutbox.state != code("1010", "취소"))
        .order_by(IfOutbox.outbox_seq.desc()).limit(1)).first()
    if last is None or not last.payload:
        return False
    try:
        body = json.loads(last.payload)
    except ValueError:
        return False
    rows = body.get("rows") if isinstance(body, dict) else None
    return bool(rows) and all(isinstance(r, dict) and r.get("deleted") for r in rows)


def is_joined(e: HrEmp) -> bool:
    """입사 전 사원(발령으로 부서가 정해지지 않은 사원)이 아닌가."""
    return bool(e.dept_seq or e.work_dept_seq or e.work_status)


# ---------------------------------------------------------------- 행 만들기

def biz_unit_row(b: DaBizUnit) -> dict:
    return {"biz_unit_cd": b.biz_unit_cd, "biz_unit_name": b.biz_unit_name, "use_yn": bool(b.use_yn),
            "changed_at": _at(b)}


def dept_row(s: Session, d: DaDept) -> dict:
    up = s.get(DaDept, d.up_dept_seq) if d.up_dept_seq else None
    bu = s.get(DaBizUnit, d.biz_unit_seq) if d.biz_unit_seq else None
    head = s.get(HrEmp, d.head_emp_seq) if d.head_emp_seq else None
    return {"dept_cd": d.dept_cd, "dept_name": d.dept_name, "up_dept_cd": up.dept_cd if up else None,
            "biz_unit_cd": bu.biz_unit_cd if bu else None, "sort_order": d.sort_order,
            "head_emp_no": head.emp_no if head else None, "begin_date": d.begin_date, "end_date": d.end_date,
            "use_yn": bool(d.use_yn), "changed_at": _at(d)}


def _dept_cd(s: Session, seq: int | None) -> str | None:
    d = s.get(DaDept, seq) if seq else None
    return d.dept_cd if d else None


def emp_row(s: Session, e: HrEmp, target: str) -> dict:
    """사원 한 행. 항목은 인터페이스마다 다르다(9.2·9.3·9.4절). 휴대전화는 어디에도 싣지 않는다."""
    cust = s.get(DaCust, e.cust_seq) if e.cust_seq else None
    if target == GW:
        return {"emp_no": e.emp_no, "emp_name": e.emp_name, "emp_name_en": e.emp_name_en, "email": e.email,
                "office_tel": e.office_tel, "dept_cd": _dept_cd(s, e.dept_seq), "work_dept_cd": _dept_cd(s, e.work_dept_seq),
                "grade": cv(e.grade), "duty": cv(e.duty), "job": cv(e.job), "work_status": cv(e.work_status),
                "employ_type": cv(e.employ_type), "emp_kind": cv(e.emp_kind), "join_date": e.join_date,
                "retire_date": e.retire_date, "cust_name": cust.cust_name if cust else None, "changed_at": _at(e)}
    if target == PMS:
        return {"emp_no": e.emp_no, "emp_name": e.emp_name, "email": e.email, "dept_cd": _dept_cd(s, e.dept_seq),
                "grade": cv(e.grade), "duty": cv(e.duty), "work_status": cv(e.work_status),
                "employ_type": cv(e.employ_type), "cust_name": cust.cust_name if cust else None,
                "changed_at": _at(e)}
    bu = s.get(DaBizUnit, e.biz_unit_seq) if e.biz_unit_seq else None
    return {"emp_no": e.emp_no, "emp_name": e.emp_name, "dept_cd": _dept_cd(s, e.dept_seq),
            "work_dept_cd": _dept_cd(s, e.work_dept_seq), "job": cv(e.job), "employ_type": cv(e.employ_type),
            "emp_kind": cv(e.emp_kind), "cust_cd": cust.cust_cd if cust else None, "work_status": cv(e.work_status),
            "biz_unit_cd": bu.biz_unit_cd if bu else None, "email": e.email, "contract_from": e.contract_from,
            "contract_to": e.contract_to, "changed_at": _at(e)}


# ---------------------------------------------------------------- 쌓기

def _enqueue(s: Session, if_no: str, bundle: str, key: str, row: dict, src: tuple[str, int | None], batch: str) -> None:
    if if_no == PMS:
        payload = {"kind": "full" if batch == "전체" else "diff", PMS_KEYS[bundle]: [row]}
    else:
        payload = {"bundle": bundle, "batch_kind": batch, "rows": [row]}
    enqueue(if_no, f"{bundle}:{key}", payload, src=src, session=s)


def _bu_of_dept(s: Session, d: DaDept) -> DaBizUnit | None:
    return s.get(DaBizUnit, d.biz_unit_seq) if d.biz_unit_seq else None


def push_biz_unit(s: Session, b: DaBizUnit, *, targets=ALL_TARGETS, batch: str = "즉시") -> int:
    """사업단위 저장(5.4절) → IF-GW-01·IF-PMS-01, 생산여부가 켜진 것은 IF-MES-01. 쌓은 건수."""
    n = 0
    row = biz_unit_row(b)
    src = ("da_biz_unit", b.biz_unit_seq)
    if GW in targets and gw_enabled(s) and _in_gw_scope(s, b.biz_unit_cd):
        _enqueue(s, GW, "biz-units", b.biz_unit_cd, row, src, batch)
        n += 1
    if PMS in targets:
        _enqueue(s, PMS, "biz-units", b.biz_unit_cd, row, src, batch)
        n += 1
    if MES in targets and (b.is_factory or was_sent(s, MES, f"biz-units:{b.biz_unit_cd}")):
        _enqueue(s, MES, "biz-units", b.biz_unit_cd, {k: row[k] for k in ("biz_unit_cd", "biz_unit_name", "use_yn", "changed_at")},
                 src, batch)
        n += 1
    return n


def _in_gw_scope(s: Session, biz_unit_cd: str | None) -> bool:
    cds = gw_target_bu_cds(s)
    return cds is None or biz_unit_cd in cds


def push_dept(s: Session, d: DaDept, *, targets=ALL_TARGETS, batch: str = "즉시") -> int:
    """부서 저장·종료(5.5절) → IF-GW-01·IF-PMS-01·IF-MES-01(생산 사업단위의 부서)."""
    n = 0
    bu = _bu_of_dept(s, d)
    row = dept_row(s, d)
    src = ("da_dept", d.dept_seq)
    if GW in targets and gw_enabled(s) and _in_gw_scope(s, bu.biz_unit_cd if bu else None):
        _enqueue(s, GW, "depts", d.dept_cd, row, src, batch)
        n += 1
    if PMS in targets:
        _enqueue(s, PMS, "depts", d.dept_cd, {k: row[k] for k in ("dept_cd", "dept_name", "up_dept_cd", "biz_unit_cd", "use_yn", "changed_at")},
                 src, batch)
        n += 1
    if MES in targets and bu is not None and (bu.is_factory or was_sent(s, MES, f"depts:{d.dept_cd}")):
        _enqueue(s, MES, "depts", d.dept_cd, {k: row[k] for k in ("dept_cd", "dept_name", "up_dept_cd", "biz_unit_cd", "use_yn", "changed_at")},
                 src, batch)
        n += 1
    return n


def _mes_target_emp(s: Session, e: HrEmp, key: str) -> bool:
    """9.4절: 생산 사업단위 소속 재직·휴직 사원과 외부직원. 퇴직으로 바뀐 사원은 이미 보낸 적이 있을 때만(MES가 퇴직 처리를 한다)."""
    bu = s.get(DaBizUnit, e.biz_unit_seq) if e.biz_unit_seq else None
    if bu is None or not bu.is_factory:
        return False
    if e.work_status == code("2003", "퇴직"):
        return was_sent(s, MES, key)
    return True


def push_emp(s: Session, e: HrEmp, *, targets=ALL_TARGETS, batch: str = "즉시", deleted: bool = False) -> int:
    """사원·외부직원 저장, 발령 반영(5.7·5.8·5.10절). 지운 사원(`deleted`)은 보낸 적이 있는 인터페이스에만 보낸다."""
    if not deleted and not is_joined(e):
        return 0
    key = f"employees:{e.emp_no}"
    src = ("hr_emp", e.emp_seq)
    bu = s.get(DaBizUnit, e.biz_unit_seq) if e.biz_unit_seq else None
    n = 0
    for if_no in targets:
        if deleted:
            if was_sent(s, if_no, key):
                _enqueue(s, if_no, "employees", e.emp_no, {"emp_no": e.emp_no, "deleted": True,
                                                           "changed_at": clock.now().isoformat()}, src, batch)
                n += 1
            continue
        if if_no == GW:
            if not gw_enabled(s):
                continue
            if not _in_gw_scope(s, bu.biz_unit_cd if bu else None):
                # 동기화 대상 밖으로 옮긴 사원: 그룹웨어는 대상 밖 사업단위의 부서를 모르므로 새 소속을
                # 보낼 수 없다. 보낸 적이 있으면 `deleted`를 한 번 보내 옛 소속의 재직 계정이 남지 않게
                # 하고, 그 뒤에는 보내지 않는다. 대상 안으로 돌아오면 아래 보통 경로가 다시 보낸다.
                if was_sent(s, GW, key) and not _last_sent_deleted(s, GW, key):
                    _enqueue(s, GW, "employees", e.emp_no, {"emp_no": e.emp_no, "deleted": True,
                                                            "changed_at": clock.now().isoformat()}, src, batch)
                    n += 1
                continue
        if if_no == MES and not _mes_target_emp(s, e, key):
            continue
        if if_no == MES and e.cust_seq:  # 받는 쪽은 거래처가 먼저 있어야 사원의 소속업체를 채운다
            n += _push_mes_cust(s, e.cust_seq, batch)
        _enqueue(s, if_no, "employees", e.emp_no, emp_row(s, e, if_no), src, batch)
        n += 1
    return n


def _push_mes_cust(s: Session, cust_seq: int, batch: str) -> int:
    """외부직원의 소속업체는 MES 거래처 대상이 된다(9.4절). 거래처 본문은 거래처 묶음(da/services)이 만든다."""
    from ..da.services import is_mes_target_cust, mes_cust_row

    c = s.get(DaCust, cust_seq)
    if c is None or not is_mes_target_cust(s, c):
        return 0
    enqueue(MES, f"customers:{c.cust_cd}", {"bundle": "customers", "batch_kind": batch, "rows": [mes_cust_row(s, c)]},
            src=("da_cust", c.cust_seq), session=s)
    return 1
