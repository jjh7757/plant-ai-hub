"""IF-MES-01 기준정보 받는 처리 `md_receive` — MES 01 7.8절, 4.2절, 7.13절, 9.2절, 연동 요청 1~12번.

주소 17개(`interfaces/master.py`)가 모두 `md_receive(묶음, req)`를 부른다. 본문은 ERP 코드가 실제로 보내는 모양이다
(`IF-MES-01-본문.md`): `{bundle, batch_kind?, rows: [행 1개]}`. 키 이름은 ERP 코드를 따른다.

## 행마다 하는 일
1. 모양 검사(필수 칸·코드 칸·날짜) — 틀리면 그 행만 `errors[]`(요청의 행이 모두 거절이면 422, 연동 요청 10번).
   글 칸의 `null`은 빈 글, 코드 칸(재직구분·고용형태·품목상태 …)의 `null`은 그 행 거절(연동 요청 6번).
2. 순서 거르기: 행의 `changed_at`이 저장된 `erp_changed_at`보다 **작을 때만** 건너뛴다(같으면 덮어쓴다, 연동 요청 7번).
3. 부모 찾기: 없으면 그 행만 보류(`기준정보 대기 {부모 묶음} {부모 키}`, 7.8절). 같은 요청 안에서 부모가 앞에 있으면 그대로 처리한다.
4. 저장: ERP 칸만 덮어쓴다(MES 칸은 그대로). 처음 받으면 MES 칸 기본값. `if_request_id`·`erp_changed_at`을 남긴다.
   작성자는 요청 문맥의 `SYSTEM-ERP`다. 삭제는 마스터 `use_yn` 0, 연결 행·`use_yn` 없는 마스터 `erp_deleted` 1.
5. 저장했으면 `release_hold("기준정보 대기 {이 묶음} {키}")` — 그 부모를 기다리던 보류 건이 다시 처리된다.
요청 끝에 경고가 있으면 알림 `IF-MD-WARN`(생산관리, 화면)을 넣는다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import log_change

from ..ifm.services import InboundRequest, InboundResult, _cancel_old_holds, hold_inbound, release_hold
from ..sy.models import SyCode, SyCodeMajor, SyUser, SyUserGroupMember
from ..sy.services import account_log, auth_log, code, code_name, grade_level, group_members
from .models import (
    MdBom, MdCrew, MdCrewMember, MdCust, MdDefectCause, MdDefectType, MdDept, MdInspItem, MdItem, MdItemProcWc,
    MdItemRouting, MdPlant, MdProc, MdProcInspItem, MdRouting, MdRoutingStep, MdWh, MdWorkcenter, MdWorker,
)

IF_NO = "IF-MES-01"
BATCH_KINDS = ("즉시", "매일", "전체")
FAR_FUTURE = date(9999, 12, 31)
POP_JOBS = ("제관", "용접", "조립", "품질검사", "NDE")  # 7.8절: 처음 받을 때 POP 사용 기본값을 켜는 직무


class RowReject(Exception):
    """행 하나를 거절한다(`errors[]`). 쓰기 전에만 던진다."""


class Missing(Exception):
    """부모가 없어 그 행을 보류한다."""

    def __init__(self, kor: str, key: str):
        super().__init__(f"{kor} {key}")
        self.kor, self.key = kor, key


@dataclass
class Ctx:
    s: Session
    req: InboundRequest
    rid: str  # 마지막 수신 요청ID(보류 재처리면 원 요청ID)

    @property
    def res(self) -> InboundResult:
        return self.req.result

    def warn(self, msg: str) -> None:
        self.res.warn(msg)


@dataclass
class Bundle:
    name: str  # 주소의 묶음
    kor: str  # 1532 소분류 이름(보류 사유·연동 키에 쓴다)
    keyfn: Callable[[dict], str]
    fn: Callable[[Ctx, dict, str], str]  # "ok" | "skip"
    models: tuple = ()  # 건수 집계용 대표 모델
    use_col: str | None = None  # 사용 건수의 기준 칸(없으면 erp_deleted)


BUNDLES: dict[str, Bundle] = {}


# ================================================================ 값 변환

def _txt(v: Any, default: str = "") -> str:
    return default if v is None else str(v).strip()


def _need(row: dict, name: str, label: str | None = None) -> str:
    v = row.get(name)
    if v is None or str(v).strip() == "":
        raise RowReject(f"{label or name}이(가) 없습니다.")
    return str(v).strip()


def _bool(v: Any, default: bool = False) -> bool:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "y", "yes")
    return bool(v)


def _int(v: Any, name: str, default: int | None = 0) -> int | None:
    if v is None or v == "":
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        raise RowReject(f"{name}이(가) 정수가 아닙니다.") from None


def _dec(v: Any, name: str) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        raise RowReject(f"{name}이(가) 숫자가 아닙니다.") from None


def _date(v: Any, name: str) -> date | None:
    if v is None or v == "":
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise RowReject(f"{name}이(가) 날짜 모양이 아닙니다.") from None


def _changed(row: dict) -> datetime | None:
    v = row.get("changed_at")
    if v is None or v == "":
        return None
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        raise RowReject("changed_at이 시각 모양이 아닙니다.") from None


def _cv(c: Ctx, v: Any, major: str, label: str, *, required: bool = True) -> str | None:
    """`{code, name}` 또는 코드 글자 → 소분류 코드. 코드 칸의 null은 필수면 거절."""
    if v is None or v == "":
        if required:
            raise RowReject(f"{label}이(가) 없습니다.")
        return None
    cd = v.get("code") if isinstance(v, dict) else v
    name = v.get("name") if isinstance(v, dict) else None
    cd = _txt(cd)
    if len(cd) == 7 and cd.isdigit() and cd.startswith(major) and c.s.get(SyCode, cd) is not None:
        return cd
    try:
        return code(major, name or cd, session=c.s)
    except LookupError:
        raise RowReject(f"{label} 값을 알 수 없습니다: {cd}") from None


def _grade_cv(c: Ctx, v: Any, major: str, label: str) -> str:
    """등급·출처: ERP는 정수(수준·순번)로 보낸다(연동 요청 2번). `{code, name}`도 받는다."""
    if isinstance(v, bool):
        raise RowReject(f"{label} 값이 틀립니다.")
    if isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit() and len(v.strip()) < 3):
        cd = f"{major}{int(v):03d}"
        if c.s.get(SyCode, cd) is None:
            raise RowReject(f"{label} 값을 알 수 없습니다: {v}")
        return cd
    return _cv(c, v, major, label)  # type: ignore[return-value]


def _stale(existing: Any, changed: datetime | None) -> bool:
    """7.8절 순서: 저장된 값보다 **작을 때만** 건너뛴다."""
    return (existing is not None and changed is not None and existing.erp_changed_at is not None
            and changed < existing.erp_changed_at)


def _stamp(c: Ctx, obj: Any, changed: datetime | None, *, deleted: bool = False) -> None:
    if changed is not None:
        obj.erp_changed_at = changed
    obj.if_request_id = (c.rid or "")[:36] or None
    obj.erp_deleted = deleted


def _one(c: Ctx, model, col, val):
    return c.s.scalar(select(model).where(col == val))


def _need_parent(c: Ctx, model, col, key: str | None, kor: str):
    """부모 행. 없으면 `Missing`(그 행 보류)."""
    obj = _one(c, model, col, key)
    if obj is None:
        raise Missing(kor, str(key))
    return obj


def _opt_link(c: Ctx, model, col, seqcol: str, key: str | None, what: str, owner: str):
    """선택 외래 코드: 있으면 키, 없으면 비우고 경고(연동 요청 9번)."""
    if not key:
        return None
    obj = _one(c, model, col, key)
    if obj is None:
        c.warn(f"{what} 없음 {key} ({owner})")
        return None
    return getattr(obj, seqcol)


# ================================================================ 사업단위 → md_plant

def _k_one(name: str) -> Callable[[dict], str]:
    return lambda row: _need(row, name)


def b_biz_units(c: Ctx, row: dict, key: str) -> str:
    changed, p = _changed(row), _one(c, MdPlant, MdPlant.biz_unit_cd, key)
    if row.get("deleted"):
        if p is None or _stale(p, changed):
            return "skip"
        p.use_yn = False
        _stamp(c, p, changed)
        return "ok"
    name = _need(row, "biz_unit_name", "사업단위명")
    if _stale(p, changed):
        return "skip"
    if p is None:
        p = MdPlant(biz_unit_cd=key, plant_name=name, use_yn=_bool(row.get("use_yn"), True), plant_abbr=key[:5],
                    pop_use_yn=False)
        c.s.add(p)
        c.warn(f"새 공장 — POP 사용 설정 필요 {key}")
    else:
        p.plant_name, p.use_yn = name, _bool(row.get("use_yn"), True)
    _stamp(c, p, changed)
    c.s.flush()
    return "ok"


# ================================================================ 부서 → md_dept

def b_depts(c: Ctx, row: dict, key: str) -> str:
    changed, d = _changed(row), _one(c, MdDept, MdDept.dept_cd, key)
    if row.get("deleted"):
        if d is None or _stale(d, changed):
            return "skip"
        d.use_yn = False
        _stamp(c, d, changed)
        return "ok"
    name = _need(row, "dept_name", "부서명")
    if _stale(d, changed):
        return "skip"
    up = _txt(row.get("up_dept_cd")) or None
    vals = dict(dept_name=name, up_dept_cd=up, biz_unit_cd=_txt(row.get("biz_unit_cd")),
                use_yn=_bool(row.get("use_yn"), True))
    if d is None:
        d = MdDept(dept_cd=key, **vals)
        c.s.add(d)
    else:
        for k, v in vals.items():
            setattr(d, k, v)
    _stamp(c, d, changed)
    c.s.flush()
    if up and _one(c, MdDept, MdDept.dept_cd, up) is None:
        c.warn(f"상위부서 없음 {up} (부서 {key})")
    return "ok"


# ================================================================ 사원 → md_worker

def _end_sessions(c: Ctx, w: MdWorker) -> None:
    """열린 POP 세션 종료 + PIN 잠금(`pop_on_leave`). 7.8절 퇴직·휴직."""
    from ..sy.pop_services import pop_on_leave

    pop_on_leave(w.worker_seq, session=c.s)


def _users_of(c: Ctx, w: MdWorker) -> list[SyUser]:
    return list(c.s.scalars(select(SyUser).where(SyUser.worker_seq == w.worker_seq, SyUser.is_deleted == False,  # noqa: E712
                                                 SyUser.is_system == False)))  # noqa: E712


def _suspend_accounts(c: Ctx, w: MdWorker, reason: str) -> None:
    stop = code("1501", "영구중지", session=c.s)
    for u in _users_of(c, w):
        if u.user_status == stop:
            continue
        old = u.user_status
        u.prev_status, u.user_status = old, stop
        account_log(c.s, "상태변경", "사용자", u.user_seq,
                    {"user_id": u.user_id, "user_status": [code_name(old), "영구중지"], "reason": reason})


def _restore_accounts(c: Ctx, w: MdWorker) -> None:
    stop = code("1501", "영구중지", session=c.s)
    for u in _users_of(c, w):
        if u.user_status == stop and u.prev_status:
            old = u.prev_status
            u.user_status, u.prev_status = old, None
            account_log(c.s, "상태변경", "사용자", u.user_seq,
                        {"user_id": u.user_id, "user_status": ["영구중지", code_name(old)], "reason": "휴직 → 재직(ERP 수신)"})


def _on_retire(c: Ctx, w: MdWorker) -> None:
    """→ 퇴직(7.8절): 계정 영구중지, PIN 잠금, POP 세션 종료, 그룹 구성원에서 뺌, 명단 종료일, 반장 비움."""
    s = c.s
    _suspend_accounts(c, w, "퇴직(ERP 수신)")
    _end_sessions(c, w)
    from ..sy.models import SyUserGroup

    for m in list(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.worker_seq == w.worker_seq))):
        g = s.get(SyUserGroup, m.group_seq)
        s.delete(m)
        auth_log(s, "삭제", "그룹구성원", group_seq=m.group_seq, target_worker_seq=w.worker_seq,
                 detail={"group_cd": g.group_cd if g else None, "emp_no": w.emp_no, "reason": "퇴직(ERP 수신)"})
    today = clock.today()
    for m in s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq == w.worker_seq)):
        if m.to_date is None or m.to_date > today:
            m.to_date = max(today, m.from_date)
    for crew in s.scalars(select(MdCrew).where(MdCrew.leader_worker_seq == w.worker_seq)):
        crew.leader_worker_seq = None
        c.warn(f"반장 퇴직 — 작업반 {crew.crew_cd} 반장을 비웠습니다 ({w.emp_no})")
    s.flush()


def _transition(c: Ctx, w: MdWorker, prev: str | None, new: str | None) -> None:
    if new == "퇴직" and prev != "퇴직":
        _on_retire(c, w)
    elif new == "휴직" and prev != "휴직":
        _suspend_accounts(c, w, "휴직(ERP 수신)")
        _end_sessions(c, w)
    elif prev == "휴직" and new == "재직":
        _restore_accounts(c, w)  # PIN 잠금은 그대로 둔다


def b_employees(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    changed, w = _changed(row), _one(c, MdWorker, MdWorker.emp_no, key)
    if row.get("deleted"):  # 연동 요청 8번: erp_deleted + 퇴직과 같은 처리
        if w is None or _stale(w, changed):
            return "skip"
        prev = code_name(w.work_status, session=s)
        w.work_status = code("2003", "퇴직", session=s)
        _stamp(c, w, changed, deleted=True)
        s.flush()
        if prev != "퇴직":
            _on_retire(c, w)
        return "ok"
    name = _need(row, "emp_name", "성명")
    employ_type = _cv(c, row.get("employ_type"), "2002", "고용형태")
    emp_kind = _cv(c, row.get("emp_kind"), "2001", "내/외부사원유형")
    status = _cv(c, row.get("work_status"), "2003", "재직구분")
    job = _cv(c, row.get("job"), "2006", "직무", required=False)
    cf, ct = _date(row.get("contract_from"), "contract_from"), _date(row.get("contract_to"), "contract_to")
    if _stale(w, changed):
        return "skip"
    # 공장(부모): 사업단위코드. 없으면 근무부서의 사업단위
    bu = _txt(row.get("biz_unit_cd")) or None
    if bu is None:
        for dc in (_txt(row.get("work_dept_cd")), _txt(row.get("dept_cd"))):
            d = _one(c, MdDept, MdDept.dept_cd, dc) if dc else None
            if d is not None and d.biz_unit_cd:
                bu = d.biz_unit_cd
                break
        plant = _one(c, MdPlant, MdPlant.biz_unit_cd, bu) if bu else None
        plant_seq = plant.plant_seq if plant else None
    else:
        plant_seq = _need_parent(c, MdPlant, MdPlant.biz_unit_cd, bu, "사업단위").plant_seq
    cust_cd = _txt(row.get("cust_cd")) or None
    cust_seq = None
    if cust_cd:
        cu = _one(c, MdCust, MdCust.cust_cd, cust_cd)
        if cu is None:
            c.warn(f"소속업체 없음 {cust_cd} (사원 {key})")
        else:
            cust_seq = cu.cust_seq
    vals = dict(worker_name=name, plant_seq=plant_seq, dept_cd=_txt(row.get("dept_cd")),
                work_dept_cd=_txt(row.get("work_dept_cd")), job=job, employ_type=employ_type, emp_kind=emp_kind,
                cust_seq=cust_seq, work_status=status, email=_txt(row.get("email")) or None, contract_from=cf,
                contract_to=ct)
    if w is None:
        ext = code_name(emp_kind, session=s) == "외부사원" or key.upper().startswith("X")
        pop = ext or (code_name(job, session=s) in POP_JOBS if job else False)
        w = MdWorker(emp_no=key, pop_yn=pop, **vals)
        s.add(w)
        _stamp(c, w, changed)
        s.flush()
        return "ok"
    prev = code_name(w.work_status, session=s)
    for k, v in vals.items():
        setattr(w, k, v)
    _stamp(c, w, changed)
    s.flush()
    _transition(c, w, prev, code_name(status, session=s))
    return "ok"


# ================================================================ 거래처 → md_cust

def _kinds(v: Any, c: Ctx) -> str:
    if v is None:
        return ""
    items = v if isinstance(v, list) else [x for x in str(v).split(",") if x.strip()]
    cds = [_cv(c, x, "1101", "거래처종류") for x in items]
    out = ""
    for cd in cds:
        nxt = f"{out},{cd}" if out else cd
        if len(nxt) > 50:
            break
        out = nxt
    return out


def b_customers(c: Ctx, row: dict, key: str) -> str:
    changed, cu = _changed(row), _one(c, MdCust, MdCust.cust_cd, key)
    if row.get("deleted"):
        if cu is None or _stale(cu, changed):
            return "skip"
        _stamp(c, cu, changed, deleted=True)
        return "ok"
    name = _need(row, "cust_name", "거래처명")
    trade = _cv(c, row.get("trade_status"), "1104", "거래상태")
    klass = _cv(c, row.get("cust_class"), "1102", "거래처분류", required=False)
    kinds = _kinds(row.get("cust_kinds"), c)
    if _stale(cu, changed):
        return "skip"
    vals = dict(cust_name=name, biz_reg_no=_txt(row.get("biz_reg_no"))[:10], cust_class=klass, cust_kinds=kinds,
                trade_status=trade)
    if cu is None:
        cu = MdCust(cust_cd=key, **vals)
        c.s.add(cu)
    else:
        for k, v in vals.items():
            setattr(cu, k, v)
    _stamp(c, cu, changed)
    c.s.flush()
    return "ok"


# ================================================================ 품목 → md_item

def _item_abbr_default(item_no: str) -> str:
    tail = re.sub(r"[^A-Z0-9]", "", item_no.split("-")[-1].upper())
    return (tail or re.sub(r"[^A-Z0-9]", "", item_no.upper()) or "ITEM")[:10]


def _raise_doc_grades(c: Ctx, it: MdItem) -> tuple[int, int]:
    """품목 등급이 오르면 그 품목에 걸린 도면·표준류 개정 중 등급이 더 낮은 것을 같은 등급으로 올린다(7.8절, 연동 계약 3절)."""
    from ..sy.attach_services import attach_raise_grade
    from .models import MdDrawing, MdDrawingItem, MdDrawingRev, MdStdDoc, MdStdDocRev, MdStdDocScope

    s = c.s
    lvl = grade_level(it.sec_grade, session=s)
    dead = code("1510", "폐지", session=s)
    n_dwg = n_doc = 0
    revs: list[tuple[str, Any, int]] = []
    for dwg_seq in s.scalars(select(MdDrawingItem.dwg_seq).where(MdDrawingItem.item_seq == it.item_seq)):
        for r in s.scalars(select(MdDrawingRev).where(MdDrawingRev.dwg_seq == dwg_seq, MdDrawingRev.status != dead)):
            revs.append(("md_drawing_rev", r, r.dwg_rev_seq))
    doc_seqs = set(s.scalars(select(MdStdDocScope.doc_seq).where(MdStdDocScope.item_seq == it.item_seq)))
    for doc_seq in doc_seqs:
        for r in s.scalars(select(MdStdDocRev).where(MdStdDocRev.doc_seq == doc_seq, MdStdDocRev.status != dead)):
            revs.append(("md_std_doc_rev", r, r.doc_rev_seq))
    for table, r, seq in revs:
        if grade_level(r.sec_grade, session=s) >= lvl:
            continue
        old = r.sec_grade
        r.sec_grade = it.sec_grade
        if getattr(r, "attach_group_seq", None):
            attach_raise_grade(r.attach_group_seq, it.sec_grade, session=s)
        log_change(table, seq, "등급올림", {"sec_grade": [old, it.sec_grade], "reason": [None, f"품목 {it.item_no} 등급 올라감(ERP 수신)"]},
                   session=s)
        if table == "md_drawing_rev":
            n_dwg += 1
        else:
            n_doc += 1
    s.flush()
    return n_dwg, n_doc


def b_items(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    changed, it = _changed(row), _one(c, MdItem, MdItem.item_no, key)
    if row.get("deleted"):
        if it is None or _stale(it, changed):
            return "skip"
        _stamp(c, it, changed, deleted=True)
        return "ok"
    name = _need(row, "item_name", "품명")
    proc_type = _cv(c, row.get("proc_type"), "1107", "조달구분")
    status = _cv(c, row.get("item_status"), "1105", "품목상태")
    grade = _grade_cv(c, row.get("sec_grade"), "1511", "등급")
    origin = _grade_cv(c, row.get("data_origin"), "1512", "출처")
    pk_kind = _cv(c, row.get("pjt_item_kind"), "1114", "프로젝트품목구분", required=False)
    cls = row.get("class_s")  # {"cd", "name"}(연동 요청 11번)
    cls_name = (cls.get("name") if isinstance(cls, dict) else cls)
    base_cd = _txt(row.get("base_unit_cd"))
    vals = dict(item_name=name, spec=_txt(row.get("spec")), asset_name=_txt(row.get("asset_name")),
                item_class_name=_txt(cls_name) or None, base_unit_cd=base_cd,
                base_unit_name=_txt(row.get("base_unit_name")) or base_cd,  # 연동 요청 3번
                proc_type=proc_type, is_lot=_bool(row.get("is_lot")), material=_txt(row.get("material")),
                drawing_no=_txt(row.get("drawing_no")) or None, drawing_url=_txt(row.get("drawing_url")) or None,
                item_status=status, erp_pjt_no=_txt(row.get("pjt_no")) or None, pjt_item_kind=pk_kind,
                unit_order=_int(row.get("unit_order"), "unit_order", None), sec_grade=grade, data_origin=origin)
    if _stale(it, changed):
        return "skip"
    if it is None:
        it = MdItem(item_no=key, item_abbr=_item_abbr_default(key), **vals)
        s.add(it)
    else:
        old_grade, old_dwg = it.sec_grade, it.drawing_no
        for k, v in vals.items():
            setattr(it, k, v)
        if old_dwg != it.drawing_no:
            c.warn(f"도면번호 변경 — 01-20 확인 ({key}: {old_dwg or '없음'} → {it.drawing_no or '없음'})")
        lo, hi = grade_level(old_grade, session=s), grade_level(grade, session=s)
        if hi < lo:
            c.warn(f"등급 낮아짐 {key} {code_name(old_grade, session=s)} → {code_name(grade, session=s)}")
    _stamp(c, it, changed)
    s.flush()
    nd, nc = _raise_doc_grades(c, it)
    if nd or nc:
        c.warn(f"등급 올림 {key} → {code_name(grade, session=s)}: 도면 개정 {nd}건, 표준류 개정 {nc}건을 같은 등급으로 올렸습니다")
    return "ok"


# ================================================================ 창고 → md_wh

def b_warehouses(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    changed, wh = _changed(row), _one(c, MdWh, MdWh.wh_cd, key)
    if row.get("deleted"):
        if wh is None or _stale(wh, changed):
            return "skip"
        wh.use_yn = False
        _stamp(c, wh, changed)
        return "ok"
    name = _need(row, "wh_name", "창고명")
    wtype = _cv(c, row.get("wh_type"), "1111", "창고종류")
    bu = _need(row, "biz_unit_cd", "사업단위코드")
    if _stale(wh, changed):
        return "skip"
    plant = _need_parent(c, MdPlant, MdPlant.biz_unit_cd, bu, "사업단위")
    os_seq = _opt_link(c, MdCust, MdCust.cust_cd, "cust_seq", _txt(row.get("cust_cd")) or None, "외주거래처", f"창고 {key}")
    vals = dict(wh_name=name, plant_seq=plant.plant_seq, wh_type=wtype, os_cust_seq=os_seq,
                use_yn=_bool(row.get("use_yn"), True))
    if wh is None:
        wh = MdWh(wh_cd=key, **vals)
        s.add(wh)
    else:
        for k, v in vals.items():
            setattr(wh, k, v)
    _stamp(c, wh, changed)
    s.flush()
    return "ok"


# ================================================================ 코드 → sy_code_major, sy_code (7.6절)

def b_codes(c: Ctx, row: dict, key: str) -> str:
    from plant_common import codes as codecache

    s = c.s
    if not (len(key) == 4 and key.isdigit()):
        raise RowReject("대분류코드는 숫자 4자리입니다.")
    m = s.get(SyCodeMajor, key)
    if m is not None and m.code_owner != "ERP":
        raise RowReject("MES 대분류와 겹침")
    changed = _changed(row)
    if _stale(m, changed):
        return "skip"
    minors = row.get("minors") if not row.get("deleted") else []
    if minors is None:
        minors = []
    if not isinstance(minors, list):
        raise RowReject("minors가 목록이 아닙니다.")
    name = _txt(row.get("major_name")) if not row.get("deleted") else (m.major_name if m else "")
    if not name:
        raise RowReject("major_name이(가) 없습니다.")
    seen: dict[str, dict] = {}
    for x in minors:
        cd = _need(x, "code", "소분류 코드")
        if not (len(cd) == 7 and cd.startswith(key)):
            raise RowReject(f"소분류 코드 {cd}가 대분류 {key}에 속하지 않습니다.")
        seen[cd] = x
    if m is None:
        m = SyCodeMajor(major_cd=key, major_name=name, code_owner="ERP", owner_doc="01", is_fixed=True, sort_order=0)
        s.add(m)
    else:
        m.major_name = name
    if changed is not None:
        m.erp_changed_at = changed
    s.flush()
    have = {x.code_cd: x for x in s.scalars(select(SyCode).where(SyCode.major_cd == key))}
    for cd, x in seen.items():
        mn = have.get(cd)
        if mn is None:
            mn = SyCode(code_cd=cd, major_cd=key, code_name=_need(x, "name", "소분류명"))
            s.add(mn)
        mn.code_name = _need(x, "name", "소분류명")
        mn.sort_order = _int(x.get("sort_order"), "sort_order", 0)
        mn.use_yn = _bool(x.get("use_yn"), True)
        if changed is not None:
            mn.erp_changed_at = changed
        mn.if_request_id = (c.rid or "")[:36] or None
    for cd, mn in have.items():  # 사라진 소분류는 지우지 않고 사용여부를 끈다
        if cd not in seen:
            mn.use_yn = False
            mn.if_request_id = (c.rid or "")[:36] or None
    s.flush()
    codecache.invalidate()
    return "ok"


# ================================================================ 공정 → md_proc

def b_processes(c: Ctx, row: dict, key: str) -> str:
    changed, p = _changed(row), _one(c, MdProc, MdProc.proc_cd, key)
    if row.get("deleted"):
        if p is None or _stale(p, changed):
            return "skip"
        p.use_yn = False
        _stamp(c, p, changed)
        return "ok"
    name = _need(row, "proc_name", "공정명")
    if _stale(p, changed):
        return "skip"
    vals = dict(proc_name=name, proc_abbr=_txt(row.get("proc_abbr")), is_proc_insp=_bool(row.get("is_proc_insp")),
                is_last_default=_bool(row.get("is_last_default")), sort_no=_int(row.get("sort_no"), "sort_no", 0),
                remark=_txt(row.get("remark")), use_yn=_bool(row.get("use_yn"), True))
    if p is None:
        p = MdProc(proc_cd=key, **vals)
        c.s.add(p)
    else:
        for k, v in vals.items():
            setattr(p, k, v)
    _stamp(c, p, changed)
    c.s.flush()
    return "ok"


# ================================================================ 공정흐름유형 → md_routing, md_routing_step

def _routing_key(row: dict) -> str:
    return f"{_need(row, 'routing_cd', '공정흐름유형코드')} {_need(row, 'routing_rev', '공정흐름차수')}"


def _find_routing(c: Ctx, cd: str, rev: str) -> MdRouting | None:
    return c.s.scalar(select(MdRouting).where(MdRouting.routing_cd == cd, MdRouting.routing_rev == rev))


def _open_wo_count(c: Ctx, routing_seq: int) -> int:
    """02 `wo_open_count_by_routing`. 아직 없거나 `NotImplementedError`면 0."""
    try:
        from ..wo.services import wo_open_count_by_routing

        return int(wo_open_count_by_routing(routing_seq, session=c.s))
    except (ImportError, NotImplementedError):
        return 0


def b_routings(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    cd, rev = key.split(" ", 1)
    if len(rev) > 2:
        raise RowReject("공정흐름차수는 2자리까지입니다.")
    changed, r = _changed(row), _find_routing(c, cd, rev)
    if row.get("deleted"):
        if r is None or _stale(r, changed):
            return "skip"
        r.use_yn = False
        _stamp(c, r, changed)
        return "ok"
    name = _need(row, "routing_name", "공정흐름유형명")
    steps = row.get("steps")
    if not isinstance(steps, list):
        raise RowReject("steps가 목록이 아닙니다.")
    parsed: dict[int, tuple[str, bool, str | None]] = {}
    for st in steps:
        no = _int(st.get("step_no"), "step_no", None)
        if no is None:
            raise RowReject("step_no가 없습니다.")
        if no in parsed:
            raise RowReject(f"step_no {no}가 겹칩니다.")
        parsed[no] = (_need(st, "proc_cd", "순서의 공정코드"), _bool(st.get("is_last")), _txt(st.get("remark")) or None)
    if _stale(r, changed):
        return "skip"
    procs: dict[str, MdProc] = {}
    for pc, _, _ in parsed.values():  # 부모: 공정(순서의 공정 전부)
        procs[pc] = _need_parent(c, MdProc, MdProc.proc_cd, pc, "공정")
    vals = dict(routing_name=name, rev_name=_txt(row.get("rev_name")), use_yn=_bool(row.get("use_yn"), True))
    before = None
    if r is None:
        r = MdRouting(routing_cd=cd, routing_rev=rev, **vals)
        s.add(r)
    else:
        before = {x.step_no: (x.proc_seq, x.is_last) for x in s.scalars(
            select(MdRoutingStep).where(MdRoutingStep.routing_seq == r.routing_seq, MdRoutingStep.erp_deleted == False))}  # noqa: E712
        for k, v in vals.items():
            setattr(r, k, v)
    _stamp(c, r, changed)
    s.flush()
    have = {x.step_no: x for x in s.scalars(select(MdRoutingStep).where(MdRoutingStep.routing_seq == r.routing_seq))}
    for no, (pc, last, rem) in parsed.items():
        x = have.get(no)
        if x is None:
            x = MdRoutingStep(routing_seq=r.routing_seq, step_no=no, proc_seq=procs[pc].proc_seq, is_last=last, remark=rem)
            s.add(x)
        else:
            x.proc_seq, x.is_last, x.remark = procs[pc].proc_seq, last, rem
        _stamp(c, x, changed)
    for no, x in have.items():  # 받은 목록에 없는 순서
        if no not in parsed:
            _stamp(c, x, changed, deleted=True)
    s.flush()
    if before is not None:
        after = {no: (procs[pc].proc_seq, last) for no, (pc, last, _) in parsed.items()}
        if before != after:
            n = _open_wo_count(c, r.routing_seq)
            if n:
                c.warn(f"공정흐름 순서 변경 {cd} {rev} — 진행 중 작업지시 {n}건이 이 차수를 쓰고 있습니다")
    return "ok"


# ================================================================ 품목별공정흐름유형 → md_item_routing

def _k_item_routing(row: dict) -> str:
    return f"{_need(row, 'item_no', '품번')} {_need(row, 'routing_cd', '공정흐름유형코드')} {_need(row, 'routing_rev', '공정흐름차수')}"


def _parents_item_routing(c: Ctx, item_no: str, cd: str, rev: str) -> tuple[MdItem, MdRouting]:
    it = _need_parent(c, MdItem, MdItem.item_no, item_no, "품목")
    r = _find_routing(c, cd, rev)
    if r is None:
        raise Missing("공정흐름유형", f"{cd} {rev}")
    return it, r


def b_item_routings(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    item_no, cd, rev = key.split(" ", 2)
    changed = _changed(row)
    it, r = _parents_item_routing(c, item_no, cd, rev)
    x = s.scalar(select(MdItemRouting).where(MdItemRouting.item_seq == it.item_seq, MdItemRouting.routing_seq == r.routing_seq))
    if _stale(x, changed):
        return "skip"
    if row.get("deleted"):
        if x is None:
            return "skip"
        _stamp(c, x, changed, deleted=True)
        return "ok"
    default = _bool(row.get("is_default"))
    if x is None:
        x = MdItemRouting(item_seq=it.item_seq, routing_seq=r.routing_seq, is_default=default)
        s.add(x)
    else:
        x.is_default = default
    _stamp(c, x, changed)
    s.flush()
    if default:  # 품목당 기본은 하나
        for o in s.scalars(select(MdItemRouting).where(MdItemRouting.item_seq == it.item_seq,
                                                       MdItemRouting.item_routing_seq != x.item_routing_seq,
                                                       MdItemRouting.is_default == True)):  # noqa: E712
            o.is_default = False
    return "ok"


# ================================================================ 워크센터 → md_workcenter

def b_workcenters(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    changed, wc = _changed(row), _one(c, MdWorkcenter, MdWorkcenter.wc_cd, key)
    if row.get("deleted"):
        if wc is None or _stale(wc, changed):
            return "skip"
        wc.use_yn = False
        _stamp(c, wc, changed)
        return "ok"
    name = _need(row, "wc_name", "워크센터명")
    kind = _cv(c, row.get("wc_kind"), "6010", "워크센터구분")
    bu = _need(row, "biz_unit_cd", "사업단위코드")
    capa = _int(row.get("day_capa_min"), "day_capa_min", 0)
    if _stale(wc, changed):
        return "skip"
    plant = _need_parent(c, MdPlant, MdPlant.biz_unit_cd, bu, "사업단위")
    os_seq = _opt_link(c, MdCust, MdCust.cust_cd, "cust_seq", _txt(row.get("os_cust_cd")) or None, "외주거래처", f"워크센터 {key}")
    wh_seq = _opt_link(c, MdWh, MdWh.wh_cd, "wh_seq", _txt(row.get("field_wh_cd")) or None, "현장창고", f"워크센터 {key}")
    vals = dict(wc_name=name, wc_kind=kind, plant_seq=plant.plant_seq, prod_dept_cd=_txt(row.get("prod_dept_cd")),
                os_cust_seq=os_seq, field_wh_seq=wh_seq, day_capa_min=capa, use_yn=_bool(row.get("use_yn"), True))
    if wc is None:
        wc = MdWorkcenter(wc_cd=key, **vals)
        s.add(wc)
    else:
        for k, v in vals.items():
            setattr(wc, k, v)
    _stamp(c, wc, changed)
    s.flush()
    if wc.use_yn:
        n = s.scalar(select(MdCrew.crew_seq).where(MdCrew.wc_seq == wc.wc_seq, MdCrew.use_yn == True).limit(1))  # noqa: E712
        if n is None:
            c.warn(f"작업반 미등록 {key}")
    return "ok"


# ================================================================ 제품별공정별워크센터 → md_item_proc_wc

def _k_item_proc_wc(row: dict) -> str:
    return (f"{_need(row, 'item_no', '품번')} {_need(row, 'routing_cd', '공정흐름유형코드')} "
            f"{_need(row, 'routing_rev', '공정흐름차수')} {_int(_need(row, 'step_no', '순서'), 'step_no')} "
            f"{_need(row, 'wc_cd', '워크센터코드')}")


def b_item_proc_wcs(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    item_no, cd, rev, step, wc_cd = key.split(" ", 4)
    step = int(step)
    changed = _changed(row)
    it, r = _parents_item_routing(c, item_no, cd, rev)
    wc = _need_parent(c, MdWorkcenter, MdWorkcenter.wc_cd, wc_cd, "워크센터")
    x = s.scalar(select(MdItemProcWc).where(
        MdItemProcWc.item_seq == it.item_seq, MdItemProcWc.routing_seq == r.routing_seq, MdItemProcWc.step_no == step,
        MdItemProcWc.wc_seq == wc.wc_seq))
    if _stale(x, changed):
        return "skip"
    if row.get("deleted"):
        if x is None:
            return "skip"
        _stamp(c, x, changed, deleted=True)
        return "ok"
    vals = dict(is_default=_bool(row.get("is_default")), proc_item_name=_txt(row.get("proc_item_name")),
                proc_item_no=_txt(row.get("proc_item_no")), std_time_min=_int(row.get("std_time_min"), "std_time_min", 0))
    if x is None:
        x = MdItemProcWc(item_seq=it.item_seq, routing_seq=r.routing_seq, step_no=step, wc_seq=wc.wc_seq, **vals)
        s.add(x)
    else:
        for k, v in vals.items():
            setattr(x, k, v)
    _stamp(c, x, changed)
    s.flush()
    if x.is_default:  # 공정마다 기본은 하나
        for o in s.scalars(select(MdItemProcWc).where(
                MdItemProcWc.item_seq == it.item_seq, MdItemProcWc.routing_seq == r.routing_seq,
                MdItemProcWc.step_no == step, MdItemProcWc.item_proc_wc_seq != x.item_proc_wc_seq,
                MdItemProcWc.is_default == True)):  # noqa: E712
            o.is_default = False
    return "ok"


# ================================================================ BOM → md_bom (설계서 7.8·6.6절, 행 모양은 IF-MES-01-본문.md 3절)

def _k_bom(row: dict) -> str:
    return f"{_need(row, 'parent_item_no', '모품번')} {_need(row, 'bom_rev', 'BOM차수')} {_int(_need(row, 'serl', '순번'), 'serl')}"


def b_boms(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    parent_no, rev, serl = key.split(" ", 2)
    serl = int(serl)
    changed = _changed(row)
    if row.get("deleted"):
        parent = _one(c, MdItem, MdItem.item_no, parent_no)
        x = parent and s.scalar(select(MdBom).where(MdBom.parent_item_seq == parent.item_seq, MdBom.bom_rev == rev,
                                                    MdBom.serl == serl))
        if x is None or _stale(x, changed):
            return "skip"
        _stamp(c, x, changed, deleted=True)
        return "ok"
    child_no = _need(row, "child_item_no", "자품번")
    numer = _dec(row.get("qty_numer"), "qty_numer")
    denom = _dec(row.get("qty_denom"), "qty_denom")
    if numer is None or denom is None or denom == 0:
        raise RowReject("소요량 분자·분모가 필요하고 분모는 0이 아니어야 합니다.")
    vf = _date(row.get("valid_from"), "valid_from")
    if vf is None:
        raise RowReject("valid_from이(가) 없습니다.")
    vt = _date(row.get("valid_to"), "valid_to") or FAR_FUTURE
    parent = _need_parent(c, MdItem, MdItem.item_no, parent_no, "품목")
    child = _need_parent(c, MdItem, MdItem.item_no, child_no, "품목")
    x = s.scalar(select(MdBom).where(MdBom.parent_item_seq == parent.item_seq, MdBom.bom_rev == rev, MdBom.serl == serl))
    if _stale(x, changed):
        return "skip"
    vals = dict(child_item_seq=child.item_seq, unit_cd=_txt(row.get("unit_cd")), qty_numer=numer, qty_denom=denom,
                valid_from=vf, valid_to=vt, remark=_txt(row.get("remark")) or None)
    if x is None:
        x = MdBom(parent_item_seq=parent.item_seq, bom_rev=rev, serl=serl, **vals)
        s.add(x)
    else:
        for k, v in vals.items():
            setattr(x, k, v)
    _stamp(c, x, changed)
    s.flush()
    return "ok"


# ================================================================ 검사항목 → md_insp_item

def b_insp_items(c: Ctx, row: dict, key: str) -> str:
    changed, x = _changed(row), _one(c, MdInspItem, MdInspItem.insp_item_cd, key)
    if row.get("deleted"):
        if x is None or _stale(x, changed):
            return "skip"
        x.use_yn = False
        _stamp(c, x, changed)
        return "ok"
    name = _need(row, "insp_item_name", "검사항목명")
    jk = _txt(row.get("judge_kind")).upper()
    if jk not in ("P", "N"):
        raise RowReject("judge_kind(판정방식)는 P 또는 N이어야 합니다.")
    vals = dict(insp_item_name=name, is_incoming=_bool(row.get("is_incoming")), is_process=_bool(row.get("is_process")),
                is_final=_bool(row.get("is_final")), method=_txt(row.get("method")), judge_kind=jk,
                std_value=_txt(row.get("std_value")), lower_limit=_dec(row.get("lower_limit"), "lower_limit"),
                upper_limit=_dec(row.get("upper_limit"), "upper_limit"), unit_name=_txt(row.get("unit_name")),
                use_yn=_bool(row.get("use_yn"), True))
    if _stale(x, changed):
        return "skip"
    if x is None:
        x = MdInspItem(insp_item_cd=key, **vals)
        c.s.add(x)
    else:
        for k, v in vals.items():
            setattr(x, k, v)
    _stamp(c, x, changed)
    c.s.flush()
    return "ok"


# ================================================================ 공정별검사항목 → md_proc_insp_item (공정 하나와 목록 전부)

def b_proc_insp_items(c: Ctx, row: dict, key: str) -> str:
    s = c.s
    changed = _changed(row)
    items = [] if row.get("deleted") else row.get("items")
    if not isinstance(items, list):
        raise RowReject("items가 목록이 아닙니다.")
    parsed: dict[tuple[str, str], dict] = {}
    for it in items:
        icd = _need(it, "insp_item_cd", "검사항목코드")
        party = _cv(c, it.get("insp_party"), "6032", "검사주체")
        witness = _cv(c, it.get("witness_kind"), "6033", "입회구분", required=False)
        parsed[(icd, party)] = dict(sort_no=_int(it.get("sort_no"), "sort_no", 0), witness_kind=witness,
                                    is_required=_bool(it.get("is_required")), remark=_txt(it.get("remark")) or None)
    proc = _one(c, MdProc, MdProc.proc_cd, key)
    existing = []
    if proc is not None:
        existing = list(s.scalars(select(MdProcInspItem).where(MdProcInspItem.proc_seq == proc.proc_seq)))
        stored = max((x.erp_changed_at for x in existing if x.erp_changed_at), default=None)
        if changed is not None and stored is not None and changed < stored:
            return "skip"
    if proc is None:
        if row.get("deleted"):
            return "skip"
        raise Missing("공정", key)
    insps: dict[str, MdInspItem] = {}
    for icd, _ in parsed:
        insps[icd] = _need_parent(c, MdInspItem, MdInspItem.insp_item_cd, icd, "검사항목")
    have = {(x.insp_item_seq, x.insp_party): x for x in existing}
    want = set()
    for (icd, party), v in parsed.items():
        k = (insps[icd].insp_item_seq, party)
        want.add(k)
        x = have.get(k)
        if x is None:
            x = MdProcInspItem(proc_seq=proc.proc_seq, insp_item_seq=k[0], insp_party=party, **v)
            s.add(x)
        else:
            for a, b in v.items():
                setattr(x, a, b)
        _stamp(c, x, changed)
    for k, x in have.items():
        if k not in want:
            _stamp(c, x, changed, deleted=True)
    s.flush()
    return "ok"


# ================================================================ 불량유형·불량원인

def b_defect_types(c: Ctx, row: dict, key: str) -> str:
    changed, x = _changed(row), _one(c, MdDefectType, MdDefectType.defect_type_cd, key)
    if row.get("deleted"):
        if x is None or _stale(x, changed):
            return "skip"
        x.use_yn = False
        _stamp(c, x, changed)
        return "ok"
    name = _need(row, "defect_type_name", "불량유형명")
    if _stale(x, changed):
        return "skip"
    insp = _opt_link(c, MdInspItem, MdInspItem.insp_item_cd, "insp_item_seq", _txt(row.get("insp_item_cd")) or None,
                     "관련 검사항목", f"불량유형 {key}")
    vals = dict(defect_type_name=name, insp_item_seq=insp, use_yn=_bool(row.get("use_yn"), True))
    if x is None:
        x = MdDefectType(defect_type_cd=key, **vals)
        c.s.add(x)
    else:
        for k, v in vals.items():
            setattr(x, k, v)
    _stamp(c, x, changed)
    c.s.flush()
    return "ok"


def b_defect_causes(c: Ctx, row: dict, key: str) -> str:
    changed, x = _changed(row), _one(c, MdDefectCause, MdDefectCause.defect_cause_cd, key)
    if row.get("deleted"):
        if x is None or _stale(x, changed):
            return "skip"
        x.use_yn = False
        _stamp(c, x, changed)
        return "ok"
    name = _need(row, "defect_cause_name", "불량원인명")
    if _stale(x, changed):
        return "skip"
    vals = dict(defect_cause_name=name, use_yn=_bool(row.get("use_yn"), True))
    if x is None:
        x = MdDefectCause(defect_cause_cd=key, **vals)
        c.s.add(x)
    else:
        for k, v in vals.items():
            setattr(x, k, v)
    _stamp(c, x, changed)
    c.s.flush()
    return "ok"


# ================================================================ 등록 (연동 키·1532 이름·건수 집계 대상)

def _reg(name: str, kor: str, keyfn, fn, models, use_col: str | None = None) -> None:
    BUNDLES[name] = Bundle(name, kor, keyfn, fn, models, use_col)


_reg("biz-units", "사업단위", _k_one("biz_unit_cd"), b_biz_units, (MdPlant,), "use_yn")
_reg("depts", "부서", _k_one("dept_cd"), b_depts, (MdDept,), "use_yn")
_reg("employees", "사원", _k_one("emp_no"), b_employees, (MdWorker,))
_reg("customers", "거래처", _k_one("cust_cd"), b_customers, (MdCust,))
_reg("items", "품목", _k_one("item_no"), b_items, (MdItem,))
_reg("warehouses", "창고", _k_one("wh_cd"), b_warehouses, (MdWh,), "use_yn")
_reg("codes", "코드", _k_one("major_cd"), b_codes, (SyCode,), "use_yn")
_reg("processes", "공정", _k_one("proc_cd"), b_processes, (MdProc,), "use_yn")
_reg("routings", "공정흐름유형", _routing_key, b_routings, (MdRouting,), "use_yn")
_reg("item-routings", "품목별공정흐름유형", _k_item_routing, b_item_routings, (MdItemRouting,))
_reg("workcenters", "워크센터", _k_one("wc_cd"), b_workcenters, (MdWorkcenter,), "use_yn")
_reg("item-proc-wcs", "제품별공정별워크센터", _k_item_proc_wc, b_item_proc_wcs, (MdItemProcWc,))
_reg("boms", "BOM", _k_bom, b_boms, (MdBom,))
_reg("insp-items", "검사항목", _k_one("insp_item_cd"), b_insp_items, (MdInspItem,), "use_yn")
_reg("proc-insp-items", "공정별검사항목", _k_one("proc_cd"), b_proc_insp_items, (MdProcInspItem,))
_reg("defect-types", "불량유형", _k_one("defect_type_cd"), b_defect_types, (MdDefectType,), "use_yn")
_reg("defect-causes", "불량원인", _k_one("defect_cause_cd"), b_defect_causes, (MdDefectCause,), "use_yn")


def check_body(bundle: str, body: Any) -> str | None:
    """본문 전체 검사(`@if_endpoint`의 validate). 틀리면 문구(→ 422)."""
    if not isinstance(body, dict):
        return "본문이 JSON 객체가 아닙니다."
    rows = body.get("rows")
    if not isinstance(rows, list) or not rows:
        return "rows가 없거나 비어 있습니다."
    if body.get("bundle") not in (None, bundle):
        return f"bundle({body.get('bundle')})이 주소의 묶음({bundle})과 다릅니다."
    if body.get("batch_kind") not in (None, *BATCH_KINDS):
        return "batch_kind는 즉시·매일·전체 중 하나입니다."
    return None


# ================================================================ 받는 처리

def md_receive(bundle: str, req: InboundRequest) -> InboundResult:
    """IF-MES-01 받는 처리(7.8절). 행마다 처리하고 `req.result`에 쌓는다."""
    b = BUNDLES[bundle]
    c = Ctx(req.session, req, req.request_id or "")
    res = req.result
    for row in req.body["rows"]:
        key = None
        try:
            if not isinstance(row, dict):
                raise RowReject("행이 객체가 아닙니다.")
            key = b.keyfn(row)
            _cancel_old_holds(c.s, IF_NO, f"{b.kor} {key}", except_seq=req.outbox_seq)  # 같은 행의 새 수신 → 옛 보류 취소
            out = b.fn(c, row, key)
        except RowReject as e:
            res.error(key or _guess_key(row), "invalid_body", str(e))
            continue
        except Missing as m:
            hold_inbound(f"기준정보 대기 {m.kor} {m.key}", rows=[row], if_key=f"{b.kor} {key}")
            continue
        if out == "skip":
            res.skip(key)
        else:
            res.ok(key)
            release_hold(f"기준정보 대기 {b.kor} {key}", session=c.s)
    _notify_warnings(c, b)
    return res


def _guess_key(row: Any) -> str | None:
    if isinstance(row, dict):
        for k, v in row.items():
            if k.endswith("_cd") or k.endswith("_no"):
                return str(v)
    return None


def _notify_warnings(c: Ctx, b: Bundle) -> None:
    """수신 경고가 있으면 `IF-MD-WARN`(생산관리, 화면)을 넣는다(7.8절). 알림 엔진이 없거나 실패해도 반영은 그대로."""
    if not c.res.warnings:
        return
    import logging

    try:
        from ..nt.services import nt_put

        users = group_members("PRODCTL", session=c.s)
        msg = " / ".join(c.res.warnings)[:400]
        nt_put("IF-MD-WARN", [("U", u) for u in users], {"ref_table": "if_log"}, {"message": f"{b.kor}: {msg}"},
               f"IF-MD-WARN:{b.name}:{hashlib.sha1(msg.encode('utf-8')).hexdigest()[:20]}", session=c.s)
    except Exception:  # noqa: BLE001
        logging.getLogger("mes.if").warning("IF-MD-WARN 알림을 넣지 못했습니다", exc_info=True)
