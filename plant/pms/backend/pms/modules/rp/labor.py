"""IF-PMS-10 실적공수 수신 (PMS 06 7.13절, 4.6절). `services.rs_receive_labor`가 이 파일의 `receive_labor`를 부른다.

본문(키는 PMS가 먼저 정했고 ERP 송신 `pj/interfaces/pms_labor.py`가 그대로 따랐다. 06 12절, `plant/pms/연동-요청.md`):
`{"erp_pjt_no": 프로젝트번호, "send_seq": 송신 순번, "ym", "is_confirmed", "sec_grade", "data_origin", "rows": [{"pjt_no", "work_date", "emp_no",
"task_key", "unit_no", "dept_cd", "src", "mh", "is_confirmed", "send_seq"}]}`. 머리의 `erp_pjt_no`(또는 `pjt_no`)·`send_seq`는 행에 같은 키가 없을 때의
기본값이다. 머리의 `ym`·`is_confirmed`·`sec_grade`·`data_origin`과 모르는 머리 키는 읽지 않는다(`ym`만 연동 키에 쓴다).
`src`는 `인적자원실적`·`MES 노무실적`, `mh`는 공수(시간, 0이면 취소), `work_date`는 `YYYY-MM-DD`.
ERP는 프로젝트 × 연월마다 한 건으로 보내고, 없어진 실적은 그 키를 공수 0으로 한 번 보낸다(그래서 본문에 없는 행을 따로 지우지 않는다).
인적자원실적은 월 단위라 일자가 그 달의 종료일(없으면 말일)로 온다.

- 연동 키(프로젝트번호 + 일자 + 사원 + 작업 키 + 원천)가 같으면 덮어쓴다. 작업 키가 없으면 빈 GUID(`EMPTY_TASK_KEY`)로 저장한다. 작업 키는 소문자로 맞춘다
  (ERP의 uniqueidentifier는 대문자로 올 수 있고 `wb_task.task_key`는 소문자다).
- 사번·작업·호기·부서를 못 찾으면 비우고 `warn`으로 알리되 행은 저장한다(프로젝트 합계가 ERP와 어긋나지 않게, 7.13절 2).
- 모르는 원천은 저장하지 않고 `error`로 돌린다.
- 프로젝트가 아직 없으면 요청 전체를 보류한다(`result` `hold`).
- `relink_labor`는 나중에 생긴 사번·작업·호기·부서로 빈 칸을 채운다(일별 집계 ①이 부른다).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code

from .cost import RowError, to_bool
from .models import EMPTY_TASK_KEY, RsLabor

SRC_NAMES = ("인적자원실적", "MES 노무실적")


def _norm_rows(body: Any) -> tuple[list[dict[str, Any]], str | None]:
    if not isinstance(body, dict) or not isinstance(body.get("rows"), list):
        return [], "본문에 rows 목록이 없습니다."
    head_no = body.get("erp_pjt_no") or body.get("pjt_no")
    head_seq = body.get("send_seq")
    rows = []
    for r in body["rows"]:
        r = dict(r) if isinstance(r, dict) else {}
        r.setdefault("pjt_no", head_no)
        if r.get("send_seq") in (None, ""):
            r["send_seq"] = head_seq
        rows.append(r)
    return rows, None


def key_of(body: Any) -> str | None:
    """연동 키. 머리에 연월이 있으면 ERP 대기열의 키와 같은 `프로젝트번호:연월`, 없으면 첫 행의 `프로젝트번호|일자|사원|작업 키|원천`."""
    if isinstance(body, dict) and body.get("ym") not in (None, "") and (body.get("erp_pjt_no") or body.get("pjt_no")):
        return f"{str(body.get('erp_pjt_no') or body.get('pjt_no')).strip()}:{str(body['ym']).strip().replace('-', '')}"
    rows, _ = _norm_rows(body)
    if not rows or not rows[0].get("pjt_no"):
        return None
    r = rows[0]
    return f"{r['pjt_no']}|{r.get('work_date')}|{r.get('emp_no')}|{r.get('task_key') or EMPTY_TASK_KEY}|{r.get('src')}"


def norm_task_key(v: Any) -> str:
    k = str(v or "").strip().lower()
    return k or EMPTY_TASK_KEY


def receive_labor(s: Session, *, body: dict[str, Any], if_request_id: str) -> dict[str, Any]:
    """7.13절 수신 처리. 출력 `{"result": "ok"|"hold", "processed", "errors": [{key, level, code, message}]}`(`hold`면 `hold_reason`이 더 있다)."""
    from ..pj.models import PjProject

    out: dict[str, Any] = {"result": "ok", "processed": 0, "errors": []}
    rows, bad = _norm_rows(body)
    if bad:
        out["errors"].append({"key": None, "level": "error", "code": "invalid", "message": bad})
        return out
    numbers = [str(r["pjt_no"]).strip() for r in rows if r.get("pjt_no")]
    projects = {p.erp_pjt_no: p for p in s.scalars(select(PjProject).where(PjProject.erp_pjt_no.in_(numbers or [""])))}
    for no in dict.fromkeys(numbers):
        if no not in projects:
            return {**out, "result": "hold", "hold_reason": f"프로젝트 없음 {no}"}
    ctx = _Lookups(s)
    now = clock.now()
    for r in rows:
        key = f"{r.get('pjt_no')}/{r.get('work_date')}/{r.get('emp_no')}/{r.get('task_key') or '-'}/{r.get('src')}"
        warns: list[tuple[str, str]] = []
        try:
            with s.begin_nested():
                stale = _one(s, r, projects, ctx, if_request_id, now, warns)
        except RowError as e:
            out["errors"].append({"key": key, "level": "error", "code": e.code, "message": e.message})
            continue
        out["processed"] += 1
        if stale:
            out["errors"].append({"key": key, "level": "warn", "code": "stale_send", "message": "늦게 도착한 옛 값"})
        for code_, msg in warns:
            out["errors"].append({"key": key, "level": "warn", "code": code_, "message": msg})
    s.flush()
    return out


class _Lookups:
    """한 요청 안에서 사번·호기·부서·작업을 한 번씩만 찾는다."""

    def __init__(self, s: Session):
        self.s = s
        self._user: dict[str, int | None] = {}
        self._dept: dict[str, int | None] = {}
        self._units: dict[int, dict[str, int]] = {}
        self._task: dict[tuple[int, str], int | None] = {}

    def user(self, emp_no: str) -> int | None:
        if emp_no not in self._user:
            from ..sy.services import user_by_emp_no

            self._user[emp_no] = user_by_emp_no(emp_no, session=self.s)
        return self._user[emp_no]

    def dept(self, dept_cd: str) -> int | None:
        if dept_cd not in self._dept:
            from ..sy.models import SyDept

            self._dept[dept_cd] = self.s.scalars(select(SyDept.dept_seq).where(SyDept.dept_cd == dept_cd)).first()
        return self._dept[dept_cd]

    def unit(self, pjt_seq: int, unit_no: str) -> int | None:
        if pjt_seq not in self._units:
            from ..mf import services as mf

            self._units[pjt_seq] = {u["erp_unit_no"]: u["unit_seq"] for u in mf.list_units(self.s, pjt_seq=pjt_seq)}
        return self._units[pjt_seq].get(unit_no)

    def task(self, pjt_seq: int, task_key: str) -> int | None:
        k = (pjt_seq, task_key)
        if k not in self._task:
            from ..pj.models import WbTask

            self._task[k] = self.s.scalars(select(WbTask.task_seq).where(WbTask.pjt_seq == pjt_seq, WbTask.task_key == task_key)).first()
        return self._task[k]


def _one(s: Session, r: dict, projects: dict, look: _Lookups, rid: str, now: datetime, warns: list[tuple[str, str]]) -> bool:
    """행 하나를 덮어쓴다. 옛 값이라 버렸으면 True."""
    if not r.get("pjt_no"):
        raise RowError("invalid", "프로젝트번호(pjt_no)가 없습니다.")
    p = projects[str(r["pjt_no"]).strip()]
    try:
        work_date = r["work_date"] if isinstance(r.get("work_date"), date) else date.fromisoformat(str(r.get("work_date"))[:10])
    except ValueError:
        raise RowError("invalid", f"일자(work_date)는 YYYY-MM-DD 형식이어야 합니다: {r.get('work_date')}") from None
    emp_no = str(r.get("emp_no") or "").strip()
    if not emp_no:
        raise RowError("invalid", "사원번호(emp_no)가 없습니다.")
    src_name = str(r.get("src") or "").strip()
    if src_name not in SRC_NAMES:
        raise RowError("unknown_src", f"모르는 원천입니다: {src_name or '(없음)'}")
    src_cd = code("6011", src_name, session=s)
    try:
        mh = Decimal(str(r.get("mh")).replace(",", ""))
    except (InvalidOperation, ValueError):
        raise RowError("invalid", f"공수(mh)가 숫자가 아닙니다: {r.get('mh')}") from None
    if not mh.is_finite() or mh < 0 or mh >= Decimal("100000"):
        raise RowError("invalid", f"공수(mh)는 0 이상 100000 미만이어야 합니다: {r.get('mh')}")
    mh = mh.quantize(Decimal("0.01"))
    seq = r.get("send_seq")
    try:
        send_seq = None if seq in (None, "") else int(seq)
    except (TypeError, ValueError):
        raise RowError("invalid", f"송신 순번(send_seq)이 정수가 아닙니다: {seq}") from None
    confirmed = to_bool(r.get("is_confirmed"))
    task_key = norm_task_key(r.get("task_key"))
    # 2~4. 사람·작업·호기·부서 찾기: 못 찾으면 비우고 경고
    user_seq = look.user(emp_no)
    if user_seq is None:
        warns.append(("unknown_emp", f"PMS에서 사번을 찾지 못했습니다: {emp_no}"))
    task_seq = None
    if task_key != EMPTY_TASK_KEY:
        task_seq = look.task(p.pjt_seq, task_key)
        if task_seq is None:
            warns.append(("unknown_task", f"이 프로젝트에서 작업 키를 찾지 못했습니다: {task_key}"))
    unit_no = str(r.get("unit_no") or "").strip()
    unit_seq = look.unit(p.pjt_seq, unit_no) if unit_no else None
    if unit_no and unit_seq is None:
        warns.append(("unknown_unit", f"호기를 찾지 못했습니다: {unit_no}"))
    dept_cd = str(r.get("dept_cd") or "").strip()
    dept_seq = look.dept(dept_cd) if dept_cd else None
    if dept_cd and dept_seq is None:
        warns.append(("unknown_dept", f"부서를 찾지 못했습니다: {dept_cd}"))
    row = s.scalars(select(RsLabor).where(RsLabor.pjt_seq == p.pjt_seq, RsLabor.work_date == work_date, RsLabor.emp_no == emp_no,
                                          RsLabor.task_key == task_key, RsLabor.src_cd == src_cd)).first()
    # 6. 순서 검사: 송신 순번이 있고 저장된 순번이 더 크면 옛 값이다. 순번이 없으면 받은 시각으로 비교하므로 늘 새 값이다.
    if row is not None and send_seq is not None and row.send_seq is not None and row.send_seq > send_seq:
        warns.clear()
        return True
    # 7. 덮어쓰기. 확정 → 잠정도 받아들이고(공수마감 취소) 공수 0은 취소로 본다(합계에서 빠진다)
    if row is None:
        s.add(RsLabor(pjt_seq=p.pjt_seq, work_date=work_date, emp_no=emp_no, user_seq=user_seq, task_key=task_key, task_seq=task_seq,
                      erp_unit_no=unit_no or None, unit_seq=unit_seq, dept_cd=dept_cd, dept_seq=dept_seq, src_cd=src_cd, mh=mh,
                      is_confirmed=confirmed, confirmed_at=now if confirmed else None, send_seq=send_seq, sent_at=now, if_request_id=rid,
                      received_at=now))
    else:
        if confirmed and not row.is_confirmed:
            row.confirmed_at = now
        elif not confirmed:
            row.confirmed_at = None
        row.user_seq, row.task_seq, row.erp_unit_no, row.unit_seq = user_seq, task_seq, unit_no or None, unit_seq
        row.dept_cd, row.dept_seq, row.mh, row.is_confirmed = dept_cd, dept_seq, mh, confirmed
        row.send_seq, row.sent_at, row.if_request_id, row.received_at = send_seq if send_seq is not None else row.send_seq, now, rid, now
    s.flush()
    return False


def relink_labor(s: Session, *, pjt_seq: int | None = None) -> int:
    """찾지 못해 비워 둔 `user_seq`·`task_seq`·`unit_seq`·`dept_seq`를 지금 찾아 채운다(7.13절 2: 사원이 IF-PMS-01로 나중에 생기는 경우).
    채운 행 수. 이미 채워진 칸은 건드리지 않는다. 일별 집계 ①이 부른다."""
    q = select(RsLabor).where((RsLabor.user_seq.is_(None)) | ((RsLabor.task_seq.is_(None)) & (RsLabor.task_key != EMPTY_TASK_KEY))
                              | ((RsLabor.unit_seq.is_(None)) & (RsLabor.erp_unit_no.is_not(None))) | ((RsLabor.dept_seq.is_(None)) & (RsLabor.dept_cd != "")))
    if pjt_seq is not None:
        q = q.where(RsLabor.pjt_seq == pjt_seq)
    look = _Lookups(s)
    n = 0
    for r in s.scalars(q):
        before = (r.user_seq, r.task_seq, r.unit_seq, r.dept_seq)
        if r.user_seq is None:
            r.user_seq = look.user(r.emp_no)
        if r.task_seq is None and r.task_key != EMPTY_TASK_KEY:
            r.task_seq = look.task(r.pjt_seq, r.task_key)
        if r.unit_seq is None and r.erp_unit_no:
            r.unit_seq = look.unit(r.pjt_seq, r.erp_unit_no)
        if r.dept_seq is None and r.dept_cd:
            r.dept_seq = look.dept(r.dept_cd)
        if before != (r.user_seq, r.task_seq, r.unit_seq, r.dept_seq):
            n += 1
    s.flush()
    return n
