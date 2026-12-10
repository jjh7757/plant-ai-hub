"""IF-PMS-10 실적공수 송신 (ERP 02 9절, 연동 계약 4.2절 IF-PMS-10, PMS 06 7.13절 `rs_receive_labor`).

보내는 주소는 `POST /if/v1/pms/labor-hours`. 프로젝트 × 연월마다 대기열 한 건(연동 키 `{프로젝트번호}:{연월}`)이고 본문에 그 달의 공수 행을 모두 싣는다.
같은 키로 다시 쌓으면 01 대기열이 보내지 않은 옛 건을 취소하고, PMS는 (프로젝트번호 + 일자 + 사원 + 작업 키 + 원천)으로 덮어쓴다.

계약은 항목만 정했고 JSON 키는 받는 쪽(PMS)이 먼저 구현하며 정한 이름을 따른다(`plant/pms/연동-요청.md` IF-PMS-10 줄, PMS `rp/labor.py`):

```
{"erp_pjt_no": "HRS-260302-001", "send_seq": 3, "sec_grade": 3, "data_origin": 1,
 "rows": [{"pjt_no": "HRS-260302-001", "work_date": "2026-12-07", "emp_no": "E2301", "task_key": "6b1f...-...", "unit_no": "HRS-260302-001-01",
           "dept_cd": "D410", "src": "MES 노무실적", "mh": 7.5, "is_confirmed": false, "send_seq": 3}, ...]}
```

- 원천 둘: `MES 노무실적`(04 `pd_work_labor`)과 `인적자원실적`(02 `pj_res_actual`, 승인된 것). 2차 화면이 없어 `pj_res_actual`이 비어 있으면 MES만 간다.
  시간 환산은 06 결산(`co/close_data.labor_hours`)과 같은 규칙이다: 취소된 작업실적은 뺀다. 노무 행의 `labor_hr`가 없으면 `work_min`÷60,
  인적자원 공수는 `승인공수`(없으면 `입력공수`) × 공수단위 환산분자 ÷ 환산분모. 합친 공수가 0인 키는 보내지 않는다.
- 합치기: 일자 × 사원 × 작업 키 × 원천(연동 계약의 키). 작업 키는 `wbs_key`(PMS의 작업 키와 같은 문자열, 소문자). 없으면 빈 글. 같은 키에 호기·부서가 여럿이면
  공수를 합치고 **호기·부서는 그 키에서 공수가 가장 큰 행의 값**(같으면 호기번호·부서코드가 앞선 것)을 대표로 싣는다 [자체]. PMS는 호기·부서를 키로 보지 않는다.
  인적자원실적은 월 단위(`work_ym`)라 일자는 그 달의 `work_to`(없으면 말일)로 싣는다 [자체]. 부서는 노무자(사원)의 근무부서(없으면 소속부서),
  인적자원은 인적자원의 근무부서를 먼저 쓴다.
- 취소: 전에 보낸 키가 이번에 없으면 그 키를 공수 0으로 한 번 보낸다. 보낸 키는 표 `pj_pms_labor_sent`(`pj/models.py`)에 남긴다(대기열 본문은 30일 뒤 정리된다).
  아직 PMS로 가지 않은 대기 건을 새 건이 대체할 때는 그 건의 공수 0 행을 새 본문에 옮겨 취소가 사라지지 않게 한다.
- 송신 순번: 프로젝트마다 늘어나는 번호(`pj_pms_labor_sent.send_seq`의 최댓값 + 1). 한 건의 모든 행과 머리에 같은 값.
- 바뀐 것이 없으면(값·호기·부서·확정 여부가 마지막에 보낸 것과 같고 취소할 키도 없으면) 보내지 않는다.
- 진행 중 프로젝트(상태 `확정`)만, 프로젝트번호가 있는 것만 보낸다. 프로젝트 권한과 무관한 시스템 송신이다.
- `sec_grade`·`data_origin`: 정수. 공수 행에는 따로 등급이 없어 프로젝트의 값을 머리에 싣는다.
"""

from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.integration.accounts import direction_code
from plant_common.integration.outbox import enqueue, outbound, state_code
from plant_common.jobs import JobContext, JobResult, job

from ...da.models import DaDept
from ...hr.models import HrEmp
from ...ifm.models import IfOutbox
from .. import master_services
from ..models import IfPmsLaborSent, PjClose, PjMhUnit, PjProject, PjResActual, PjResource, PjUnit

IF_NO = "IF-PMS-10"
PATH = "/if/v1/pms/labor-hours"
TASK = "IF-PMS-10.DAILY"
SRC_PJ, SRC_MES = "인적자원실적", "MES 노무실적"
Q2 = Decimal("0.01")

outbound(IF_NO, path=PATH)


def if_key(pjt_no: str, ym: str) -> str:
    return f"{pjt_no}:{ym}"


def month_range(ym: str) -> tuple[date, date]:
    y, m = int(ym[:4]), int(ym[4:])
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def prev_ym(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[4:])
    return f"{y - 1}12" if m == 1 else f"{y}{m - 1:02d}"


Key = tuple[date, str, str, str]  # 일자, 사번, 작업 키, 원천


@dataclass
class _Part:
    hours: Decimal
    unit_no: str
    dept_cd: str


@dataclass
class _Cell:
    parts: list[_Part] = field(default_factory=list)

    def hours(self) -> Decimal:
        return sum((p.hours for p in self.parts), Decimal(0))

    def rep(self) -> _Part:
        """대표 호기·부서: 공수가 가장 큰 행(같으면 호기번호·부서코드가 앞선 것)."""
        return sorted(self.parts, key=lambda p: (-p.hours, p.unit_no, p.dept_cd))[0]


def collect(s: Session, pjt_seq: int, ym: str) -> dict[Key, dict]:
    """그 프로젝트·연월의 공수를 연동 키별로 합친다. `{키: {"mh": Decimal(소수 둘), "unit_no", "dept_cd"}}`. 공수가 0인 키는 없다."""
    from ...pd.models import PdWorkLabor, PdWorkResult

    first, last = month_range(ym)
    emps: dict[int, tuple[str, str]] = {}
    depts = {d.dept_seq: d.dept_cd for d in s.scalars(select(DaDept))}
    units = {u.unit_seq: u.unit_no or "" for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq))}

    def emp(emp_seq: int | None) -> tuple[str, str] | None:
        if emp_seq is None:
            return None
        if emp_seq not in emps:
            e = s.get(HrEmp, emp_seq)
            emps[emp_seq] = (e.emp_no, depts.get(e.work_dept_seq or e.dept_seq, "") if (e.work_dept_seq or e.dept_seq) else "") if e else ("", "")
        return emps[emp_seq] if emps[emp_seq][0] else None

    cells: dict[Key, _Cell] = {}

    def add(key: Key, hours: Decimal, unit_seq: int | None, dept_cd: str) -> None:
        cells.setdefault(key, _Cell()).parts.append(_Part(hours, units.get(unit_seq, "") if unit_seq else "", dept_cd or ""))

    # 04 노무실적(취소된 작업실적 제외, `co/close_data.labor_hours`와 같은 규칙)
    q = (select(PdWorkLabor, PdWorkResult).join(PdWorkResult, PdWorkResult.result_seq == PdWorkLabor.result_seq)
         .where(PdWorkResult.is_canceled.is_(False), PdWorkLabor.pjt_seq == pjt_seq))
    for lab, res in s.execute(q):
        d = lab.work_date or res.work_date
        if d is None or not first <= d <= last:
            continue
        hours = Decimal(str(lab.labor_hr)) if lab.labor_hr is not None else Decimal(int(lab.work_min or 0)) / Decimal(60)
        if hours == 0:
            continue
        e = emp(lab.emp_seq)
        if e is None:
            continue
        add((d, e[0], (lab.wbs_key or res.wbs_key or "").lower(), SRC_MES), hours, lab.unit_seq, e[1])

    # 02 인적자원실적(승인된 것)
    mh_units = {u.mh_unit_seq: u for u in s.scalars(select(PjMhUnit))}
    q2 = (select(PjResActual, PjResource).join(PjResource, PjResource.res_seq == PjResActual.res_seq)
          .where(PjResActual.pjt_seq == pjt_seq, PjResActual.work_ym == ym, PjResActual.is_approved.is_(True)))
    for act, res in s.execute(q2):
        mh = act.appr_mh if act.appr_mh is not None else act.work_mh
        if mh is None:
            continue
        mu = mh_units.get(act.mh_unit_seq)
        num, den = (Decimal(str(mu.conv_num)), Decimal(str(mu.conv_den))) if mu else (Decimal(1), Decimal(1))
        hours = Decimal(str(mh)) * num / (den or Decimal(1))
        if hours == 0:
            continue
        e = emp(res.emp_seq)
        if e is None:  # 사번이 없는 외부자원은 보낼 수 없다
            continue
        dept = depts.get(res.work_dept_seq) if res.work_dept_seq else None
        d = act.work_to if act.work_to and first <= act.work_to <= last else last
        add((d, e[0], (act.wbs_key or "").lower(), SRC_PJ), hours, act.unit_seq, dept or e[1])

    out: dict[Key, dict] = {}
    for key, cell in cells.items():
        mh = cell.hours().quantize(Q2, rounding=ROUND_HALF_UP)
        if mh == 0:
            continue
        rep = cell.rep()
        out[key] = {"mh": mh, "unit_no": rep.unit_no, "dept_cd": rep.dept_cd}
    return out


def _row(pjt_no: str, key: Key, mh: Decimal, unit_no: str, dept_cd: str, confirmed: bool, send_seq: int) -> dict:
    d, emp_no, task_key, src = key
    return {"pjt_no": pjt_no, "work_date": d.isoformat(), "emp_no": emp_no, "task_key": task_key, "unit_no": unit_no or None, "dept_cd": dept_cd,
            "src": src, "mh": float(mh), "is_confirmed": confirmed, "send_seq": send_seq}


def _waiting_zero_rows(s: Session, pjt_no: str, ym: str) -> list[dict]:
    """아직 PMS로 가지 않은 같은 키의 대기 건이 가진 공수 0(취소) 행. 새 건이 그 건을 대체해도 취소가 사라지지 않게 옮긴다."""
    old = s.scalars(select(IfOutbox).where(IfOutbox.if_no == IF_NO, IfOutbox.if_key == if_key(pjt_no, ym), IfOutbox.direction == direction_code("보냄"),
                                           IfOutbox.state == state_code("대기"))).all()
    out: list[dict] = []
    for o in old:
        try:
            body = json.loads(o.payload or "null") or {}
        except ValueError:
            continue
        out += [dict(r) for r in body.get("rows", []) if float(r.get("mh") or 0) == 0]
    return out


def send(s: Session, pjt_seq: int, ym: str, *, confirmed: bool) -> bool:
    """그 프로젝트·연월의 실적공수를 IF-PMS-10으로 쌓는다(같은 트랜잭션). 보낼 것이 없거나 바뀐 것이 없으면 거짓."""
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).first()  # noqa: E712
    if p is None or not p.pjt_no or p.status_cd != code("7003", "확정"):
        return False
    cur = collect(s, pjt_seq, ym)
    sent = {(r.work_date, r.emp_no, r.task_key, r.src): r for r in s.scalars(select(IfPmsLaborSent).where(IfPmsLaborSent.pjt_seq == pjt_seq, IfPmsLaborSent.ym == ym))}
    cancels = [k for k, r in sent.items() if k not in cur and Decimal(str(r.mh)) != 0]
    changed = bool(cancels) or any(
        k not in sent or Decimal(str(sent[k].mh)) != v["mh"] or (sent[k].unit_no or "") != v["unit_no"] or (sent[k].dept_cd or "") != v["dept_cd"]
        or bool(sent[k].is_confirmed) != confirmed for k, v in cur.items())
    if not changed:
        return False
    send_seq = int(s.scalar(select(func.max(IfPmsLaborSent.send_seq)).where(IfPmsLaborSent.pjt_seq == pjt_seq)) or 0) + 1
    rows = [_row(p.pjt_no, k, v["mh"], v["unit_no"], v["dept_cd"], confirmed, send_seq) for k, v in sorted(cur.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3]))]
    for k in sorted(cancels):
        r = sent[k]
        rows.append(_row(p.pjt_no, k, Decimal(0), r.unit_no or "", r.dept_cd or "", confirmed, send_seq))
    have = {(r["work_date"], r["emp_no"], r["task_key"], r["src"]) for r in rows}
    for z in _waiting_zero_rows(s, p.pjt_no, ym):  # 대체될 대기 건의 취소를 옮긴다
        if (z.get("work_date"), z.get("emp_no"), z.get("task_key"), z.get("src")) not in have:
            rows.append({**z, "is_confirmed": confirmed, "send_seq": send_seq})
            have.add((z.get("work_date"), z.get("emp_no"), z.get("task_key"), z.get("src")))
    for k, v in cur.items():
        _remember(s, pjt_seq, ym, k, sent.get(k), v["mh"], v["unit_no"], v["dept_cd"], confirmed, send_seq)
    for k in cancels:
        _remember(s, pjt_seq, ym, k, sent[k], Decimal(0), sent[k].unit_no or "", sent[k].dept_cd or "", confirmed, send_seq)
    s.flush()
    payload = {"erp_pjt_no": p.pjt_no, "send_seq": send_seq, "ym": ym, "is_confirmed": confirmed,
               "sec_grade": int(p.sec_grade) if p.sec_grade is not None else None,
               "data_origin": int(p.data_origin) if p.data_origin is not None else None, "rows": rows}
    enqueue(IF_NO, if_key(p.pjt_no, ym), payload, src=("pj_project", pjt_seq), sec_grade=p.sec_grade, session=s)
    return True


def _remember(s: Session, pjt_seq: int, ym: str, key: Key, row: IfPmsLaborSent | None, mh: Decimal, unit_no: str, dept_cd: str, confirmed: bool, send_seq: int) -> None:
    if row is None:
        row = IfPmsLaborSent(pjt_seq=pjt_seq, ym=ym, work_date=key[0], emp_no=key[1], task_key=key[2], src=key[3])
        s.add(row)
    row.mh, row.unit_no, row.dept_cd, row.is_confirmed, row.send_seq = mh, unit_no, dept_cd, confirmed, send_seq


def projects_of(s: Session, biz_unit_seq: int | None = None) -> list[PjProject]:
    """보낼 프로젝트(현재 차수, 상태 확정, 프로젝트번호 있음)."""
    q = select(PjProject).where(PjProject.is_current == True, PjProject.status_cd == code("7003", "확정"), PjProject.pjt_no.is_not(None))  # noqa: E712
    if biz_unit_seq is not None:
        q = q.where(PjProject.biz_unit_seq == biz_unit_seq)
    return list(s.scalars(q.order_by(PjProject.pjt_seq)))


def is_mh_closed(s: Session, biz_unit_seq: int | None, ym: str) -> bool:
    if biz_unit_seq is None:
        return False
    row = s.scalars(select(PjClose).where(PjClose.biz_unit_seq == biz_unit_seq, PjClose.close_ym == ym)).first()
    return bool(row and row.is_mh_closed)


def on_mh_close(s: Session, biz_unit_seq: int, ym: str, is_mh_closed_now: bool) -> None:
    """공수마감 hook: 마감하면 그 달 값을 확정으로, 마감을 취소하면 잠정으로 더 큰 송신 순번으로 다시 보낸다."""
    for p in projects_of(s, biz_unit_seq):
        send(s, p.pjt_seq, ym, confirmed=is_mh_closed_now)


master_services.register_mh_close_hook(on_mh_close)


def daily(s: Session, today: date) -> tuple[int, int]:
    """당월과 전월 가운데 공수마감이 안 된 달을 잠정으로 보낸다. (보낸 건수, 살펴본 프로젝트·연월 수)."""
    cur = f"{today.year}{today.month:02d}"
    sent = looked = 0
    for p in projects_of(s):
        for ym in (cur, prev_ym(cur)):
            if is_mh_closed(s, p.biz_unit_seq, ym):
                continue
            looked += 1
            sent += send(s, p.pjt_seq, ym, confirmed=False)
    return sent, looked


@job(TASK)
def send_daily_labor(ctx: JobContext) -> JobResult:
    sent, looked = daily(ctx.session, ctx.now.date())
    return JobResult(processed=sent, detail=f"실적공수 {looked}건 점검, 송신 {sent}건")
