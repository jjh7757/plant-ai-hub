"""06-09 데이터북현황의 행 만들기(MES 06 5.9절, 7.15절). 읽기만 한다.

- 행은 02 `wo_plan`에 생산계획이 있는 호기 모두다(공장 + 호기번호). 데이터북이 없으면 데이터북 칸이 "없음"이다(규칙 ①).
- **막음 수·미결 부적합 수·막는 항목 요약은 마지막 점검의 값이다**(규칙 ③). 화면을 열 때 다시 점검하지 않는다. 점검한 적이 없으면 비운다.
  미결 부적합 수는 마지막 점검의 `미결부적합` 항목에서 읽고, 그 점검에서 "확인 불가"였으면(수를 알 수 없음) 비운다.
- 필수 목차(수록/전체)·누락 수·판단대기 수는 지금의 목차 수록 상태(`db_book_sec`)다.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock

from ..sy import services as _sy
from ..wo.models import WoPlan, WoWorkorder
from .check_services import block_summary
from .common import secs_of
from .models import DbBook, DbSubmit
from .print_services import check_view


def status_rows(s: Session, plants: list[int], *, pjt_no: str | None = None, unit_no: str | None = None, status: str | None = None, due_soon: bool = False,
                block_only: bool = False, changed_only: bool = False, include_none: bool = True, book_no: str | None = None) -> list[dict]:
    today = clock.today()
    warn = _sy.env_int("db.due_warn_days", 30, session=s)
    void_cd = _sy.code("6510", "무효", session=s)
    plans_by_unit: dict[tuple[int, str], list[WoPlan]] = {}
    q = select(WoPlan).where(WoPlan.plant_seq.in_(plants or [-1]), WoPlan.unit_no.is_not(None), WoPlan.unit_no != "").order_by(WoPlan.plan_seq)
    if pjt_no:
        q = q.where(WoPlan.pjt_no == pjt_no.strip())
    if unit_no:
        q = q.where(WoPlan.unit_no == unit_no.strip())
    for p in s.scalars(q):
        plans_by_unit.setdefault((p.plant_seq, p.unit_no), []).append(p)
    books = {(b.plant_seq, b.unit_no): b for b in s.scalars(select(DbBook).where(DbBook.plant_seq.in_(plants or [-1]), DbBook.status != void_cd))}
    # 생산계획이 MES에 없는 호기의 데이터북(예: 이 시스템을 쓰기 전에 납품한 호기의 발행본)도 현황에서 빠지면 안 된다 — 데이터북만으로 한 줄을 만든다
    for (plant_seq, u), b in books.items():
        if (plant_seq, u) in plans_by_unit or (pjt_no and b.pjt_no != pjt_no.strip()) or (unit_no and b.unit_no != unit_no.strip()):
            continue
        plans_by_unit[(plant_seq, u)] = []
    done_cd, cancel_cd = _sy.code("2501", "완료", session=s), _sy.code("2501", "취소", session=s)
    rows = []

    def _pjt(key, plans):
        return (plans[0].pjt_no if plans else books[key].pjt_no) or ""

    for (plant_seq, u), plans in sorted(plans_by_unit.items(), key=lambda kv: (_pjt(kv[0], kv[1]), kv[0][1])):
        latest = max(plans, key=lambda p: (p.last_recv_at, p.plan_seq)) if plans else None
        b = books.get((plant_seq, u))
        if b is None and not include_none:
            continue
        if book_no and (b is None or b.book_no != book_no.strip()):
            continue
        due = b.deliv_plan_date if b is not None and b.deliv_plan_date else (latest.unit_due_date if latest is not None else None)
        days = (due - today).days if due else None
        st = _sy.code_name(b.status, session=s) if b is not None else None
        if status and (b is None or b.status != status):
            continue
        if due_soon and (days is None or days > warn):
            continue
        if block_only and (b is None or not b.block_cnt):
            continue
        if changed_only and (b is None or not b.changed_after_issue):
            continue
        # 생산계획(완료/전체): 취소가 아닌 작업지시가 모두 완료인 생산계획
        done = 0
        for p in plans:
            sts = list(s.scalars(select(WoWorkorder.status).where(WoWorkorder.plan_seq == p.plan_seq)))
            live = [x for x in sts if x != cancel_cd]
            done += 1 if live and all(x == done_cd for x in live) else 0
        head = latest if latest is not None else b  # 생산계획이 없으면 데이터북 머리의 값
        r = {"plant_seq": plant_seq, "pjt_no": head.pjt_no, "unit_no": u, "unit_name": head.unit_name, "cust_name": head.cust_name, "book_seq": None,
             "book_no": None, "status": None, "status_name": "없음", "cur_rev": None, "issued_at": None, "deliv_plan_date": due, "days_left": days,
             "req_filled": None, "req_total": None, "req_text": None, "missing_cnt": None, "pending_cnt": None, "last_check_at": None, "block_cnt": None,
             "warn_cnt": None, "check_text": None, "block_summary": None, "open_ncr_cnt": None, "changed_after_issue": None, "last_submit_text": None,
             "plan_text": f"{done}/{len(plans)}", "sec_grade": head.sec_grade}
        if b is not None:
            cv = check_view(s, b.last_check_seq)
            secs = secs_of(s, b.book_seq)
            req = [x for x in secs if _sy.code_name(x.req_kind, session=s) == "필수"]
            filled = sum(1 for x in req if _sy.code_name(x.fill_status, session=s) == "수록")
            ncr = None
            if cv:
                it = next((i for i in cv["items"] if i["check_name"] == "미결부적합"), None)
                if it is not None and it["result_name"] != "막음":
                    ncr = 0
                elif it is not None and (it.get("detail") or "").startswith("확인 불가"):
                    ncr = None
                elif it is not None:
                    ncr = it["target_cnt"]
            sub = s.scalars(select(DbSubmit).where(DbSubmit.book_seq == b.book_seq).order_by(DbSubmit.submit_date.desc(), DbSubmit.submit_seq.desc())).first()
            from .models import DbIssue

            issued_at = s.scalar(select(func.max(DbIssue.issued_at)).where(DbIssue.book_seq == b.book_seq))
            r.update(book_seq=b.book_seq, book_no=b.book_no, status=b.status, status_name=st, cur_rev=b.cur_rev, issued_at=issued_at, req_filled=filled,
                     req_total=len(req), req_text=f"{filled}/{len(req)}", missing_cnt=sum(1 for x in secs if _sy.code_name(x.fill_status, session=s) == "누락"),
                     pending_cnt=sum(1 for x in secs if _sy.code_name(x.fill_status, session=s) == "판단대기"), last_check_at=cv["run_at"] if cv else None,
                     block_cnt=b.block_cnt if cv else None, warn_cnt=b.warn_cnt if cv else None,
                     check_text=(f"{cv['run_at']:%m-%d %H:%M} 막음 {b.block_cnt}·경고 {b.warn_cnt}" if cv else None),
                     block_summary=block_summary(cv["items"]) if cv else None, open_ncr_cnt=ncr, changed_after_issue=bool(b.changed_after_issue),
                     last_submit_text=(f"{sub.submit_date} {sub.to_org}" if sub else None), sec_grade=b.sec_grade)
        rows.append(r)
    return rows
