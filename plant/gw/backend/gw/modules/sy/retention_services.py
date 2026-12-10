"""01-25 보관정책설정이 쓰는 처리 (그룹웨어 01 5.25절, 3.8절, 7.16절).

- [로그 기간 설정] 한 줄 = `sy_retention` 한 줄(보관대상). 기간 저장은 **최소(`min_value`)보다 짧게 할 수 없다**(422, 칸까지).
  기간을 줄이면 사유를 받고 `SY-POLICY-CHANGE`를 보안감사에 보낸다. 줄인 기간은 다음 `SY.LOG.PURGE`(매월 1일)부터 쓴다(저장만 하면 된다).
  변경 전·후는 공용 변경 기록(`sy_retention`·`sy_env`가 `__change_log__`)이 남긴다.
- [보관 정책 설정]의 결재 문서 보존 기간은 환경설정 `sy.doc_retain_years`, 첨부 기본 보존 기간은 `att.retain_years`다(03·02·`attach`가 읽는다).
  1년 이상 99년 이하(설계서가 비운 범위). 줄이면 같은 규칙(사유·알림).
- 정리 안 함·파일 삭제 대상(결재 처리 이력, 직인 사용 기록, 첨부 파일)은 이 화면에서 기간을 정할 수 없다. 문서와 함께 남겨야 하는 기록이라
  기간을 넣으면 지워지기 때문이다(설계서가 비운 세부, 더 막는 쪽).
- 단위(일·월·년)는 월↔년만 서로 바꿀 수 있다(최소를 정확히 옮길 수 있을 때만). 일은 월·년과 바꿀 수 없다(최소가 어긋나기 때문).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import FieldError, Invalid

from ..nt.services import nt_put
from .admin_services import actor_seq, person_name
from .models import SyAttachFile, SyAttachGroup, SyRetention, SyUser
from .purge_services import UNITS, registered_tables
from .services import env, env_set, group_members

DOC_KEY, ATT_KEY = "sy.doc_retain_years", "att.retain_years"
YEARS_MIN, YEARS_MAX = 1, 99
NO_PERIOD_KINDS = ("정리 안 함", "파일 삭제")


def _months(value: int, unit: str) -> tuple[str, int]:
    """기간을 견줄 수 있는 꼴로: 월·년은 달 수, 일은 날수. (종류, 양)."""
    return ("m", value * (12 if unit == "년" else 1)) if unit in ("월", "년") else ("d", value)


def shorter(new: tuple[int, str], old: tuple[int, str]) -> bool:
    """`new`가 `old`보다 짧은가(같은 종류끼리). 종류가 다르면 다른 단위로 바꾼 것이라 이 함수 앞에서 막힌다."""
    (k1, a), (k2, b) = _months(*new), _months(*old)
    return k1 == k2 and a < b


def display_tables(s: Session, r: SyRetention) -> str:
    """[로그 기간 설정]의 테이블 칸(회색): 등록된(`@purge`) 테이블을 쉼표로, 등록이 없으면 seed 표시 이름."""
    code_nm = code_name(r.target_cd, session=s)
    regs = registered_tables(code_nm) if code_nm else []
    if not regs:
        return r.table_name
    seed = [t.strip() for t in (r.table_name or "").split(",") if t.strip()]
    return ", ".join(regs + [t for t in seed if t not in regs])


def notify_policy_change(s: Session, item: str, change: str, reason: str | None, ref_table: str, ref_seq: int | None) -> None:
    """`SY-POLICY-CHANGE`를 보안감사에 보낸다(7.12절). 받을 사람이 없으면 건너뛴다."""
    audit = [(u, "보안감사") for u in group_members("AUDIT", session=s)]
    if not audit:
        return
    me = actor_seq()
    u = s.get(SyUser, me) if me else None
    nt_put("SY-POLICY-CHANGE", audit, {"ref_table": ref_table, "ref_seq": ref_seq, "sec_grade": None},
           {"item": item, "change": change, "by_name": person_name(s, u) if u else "시스템", "reason": reason or ""}, None, session=s)


def overdue_counts(s: Session) -> dict:
    """회색 칸: 보존 기한이 지난 문서 수(03 `ap_retain_overdue_count`)와 첨부 수(보존 기한이 지난 묶음의 삭제 표시 없는 파일 수).
    03을 위로 import하지 않으려고 늦게 부른다."""
    from ..ap.reads import ap_retain_overdue_count

    today = clock.today()
    files = s.scalar(select(func.count()).select_from(SyAttachFile).join(
        SyAttachGroup, SyAttachGroup.attach_group_seq == SyAttachFile.attach_group_seq)
        .where(SyAttachGroup.retain_until < today, SyAttachFile.is_deleted == False)) or 0  # noqa: E712
    return {"docs": int(ap_retain_overdue_count(session=s)["docs"]), "files": int(files)}


def policy_head(s: Session) -> dict:
    c = overdue_counts(s)
    return {"policy_seq": 1, "doc_retain_years": int(env(DOC_KEY, "10", session=s) or 10),
            "att_retain_years": int(env(ATT_KEY, "10", session=s) or 10), "overdue_action": "표시만",
            "overdue_docs": c["docs"], "overdue_files": c["files"], "change_reason": None}


def _years(head: dict, name: str, label: str, errs: list[FieldError]) -> int | None:
    v = head.get(name)
    if v is None:
        errs.append(FieldError("head", None, name, f"{label}은(는) 필수 항목입니다."))
        return None
    if not YEARS_MIN <= int(v) <= YEARS_MAX:
        errs.append(FieldError("head", None, name, f"{label}은(는) {YEARS_MIN}~{YEARS_MAX}년 사이여야 합니다."))
        return None
    return int(v)


def save_retention(s: Session, head: dict | None, rows: list[dict]) -> dict:
    """저장 한 번(머리의 보존 기간 + 로그 기간 행들). `{changed, shortened: [{item, change}]}`.
    `rows`는 `_state`가 `U`인 행(`ret_seq`, `keep_value`, `keep_unit`, 나머지는 무시). 검사가 하나라도 걸리면 아무것도 바꾸지 않는다."""
    errs: list[FieldError] = []
    plan: list[tuple[SyRetention, int, str, int | None, str]] = []  # (행, 새 값, 새 단위, 새 최소, 새 단위로 쓴 최소 단위)
    shortened: list[tuple[str, str, str, int | None]] = []  # (item, change, ref_table, ref_seq)
    changed = 0

    # --- 머리: 결재 문서·첨부 보존 기간(년)
    envs: list[tuple[str, int]] = []
    if head:
        for name, key, label in (("doc_retain_years", DOC_KEY, "결재 문서 보존 기간(년)"), ("att_retain_years", ATT_KEY, "첨부 기본 보존 기간(년)")):
            if name not in head:
                continue
            new = _years(head, name, label, errs)
            old = int(env(key, "10", session=s) or 10)
            if new is not None and new != old:
                envs.append((key, new))
                if new < old:
                    shortened.append((label, f"{old}년 → {new}년", "sy_env", None))

    # --- 행: 로그 기간
    for i, r in enumerate(rows):
        if r.get("_state") != "U":
            continue
        row = s.get(SyRetention, r.get("ret_seq"))
        if row is None:
            errs.append(FieldError("retention", i, "keep_value", "없는 보관대상입니다. 다시 조회하십시오."))
            continue
        from plant_common.screen import check_updated_at

        check_updated_at(row, r.get("updated_at"))
        name = code_name(row.target_cd, session=s) or row.target_cd
        kind = code_name(row.purge_kind, session=s)
        new_v, new_u = r.get("keep_value"), (r.get("keep_unit") or row.keep_unit)
        if new_v == row.keep_value and new_u == row.keep_unit:
            continue
        if kind in NO_PERIOD_KINDS:
            errs.append(FieldError("retention", i, "keep_value", f"{name}은(는) 정리하지 않는 기록이라 기간을 정할 수 없습니다."))
            continue
        if new_v is None or int(new_v) < 1:
            errs.append(FieldError("retention", i, "keep_value", f"{name}의 보관 기간은 1 이상이어야 합니다."))
            continue
        new_v = int(new_v)
        if new_u not in UNITS:
            errs.append(FieldError("retention", i, "keep_unit", "단위는 일·월·년 중 하나입니다."))
            continue
        new_min = row.min_value
        if new_u != row.keep_unit:
            if (new_u == "일") != (row.keep_unit == "일"):
                errs.append(FieldError("retention", i, "keep_unit", "일 단위와 월·년 단위는 서로 바꿀 수 없습니다."))
                continue
            if row.min_value is not None:
                kind_, months = _months(row.min_value, row.keep_unit)
                per = 12 if new_u == "년" else 1
                if months % per:
                    errs.append(FieldError("retention", i, "keep_unit", f"최소 기간({row.min_value}{row.keep_unit})을 {new_u} 단위로 정확히 나타낼 수 없습니다."))
                    continue
                new_min = months // per
        if new_min is not None and shorter((new_v, new_u), (new_min, new_u)):
            errs.append(FieldError("retention", i, "keep_value", f"{name}의 보관 기간은 최소({new_min}{new_u})보다 짧게 저장할 수 없습니다."))
            continue
        if row.keep_value is not None and shorter((new_v, new_u), (row.keep_value, row.keep_unit)):
            shortened.append((f"보관 기간 {name}", f"{row.keep_value}{row.keep_unit} → {new_v}{new_u}", "sy_retention", row.ret_seq))
        plan.append((row, new_v, new_u, new_min, new_u))

    reason = ((head or {}).get("change_reason") or "").strip()
    if shortened and not reason:
        errs.append(FieldError("head", None, "change_reason", "보관 기간을 줄이려면 변경 사유가 필요합니다."))
    if errs:
        raise Invalid(errs[0].message, errs)

    for key, v in envs:
        env_set(key, str(v), session=s)
        changed += 1
    for row, v, u, mn, _ in plan:
        row.keep_value, row.keep_unit, row.min_value = v, u, mn
        changed += 1
    s.flush()
    for item, change, tbl, seq in shortened:
        notify_policy_change(s, item, change, reason, tbl, seq)
    return {"changed": changed, "shortened": [{"item": a, "change": b} for a, b, _, _ in shortened]}
