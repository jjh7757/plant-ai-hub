"""05-09 납기·출하 일정, 05-10 납기·출하 관리, 05-11 `납기·출하` 탭이 같이 쓰는 행 만들기 (설계서 05 5.9~5.11절, 7.6·7.7절).

- `scope_units`: 보이는 프로젝트(`visible_projects`)의 호기. 사업부·프로젝트·매출처·내 프로젝트만으로 거른다.
- `unit_rows`: 호기 한 줄 = 5.9절 왼쪽 표 + 5.10절 `호기별 출하` 열. 예상 출하일·출하 여유는 02 `unit_forecast`의 지금 값, 납기 판정은 매일 배치 값, `준수율 셈 대상`은 `due.otd_units`(7.7절)다.
- `deliv_rows`·`ship_rows`: 5.10절 `납품품목`·`출하 실적` 탭. 출고취소 줄은 `is_cancel`(화면이 빨간 줄로 보인다).
- `timeline_rows`: 5.9절 오른쪽 타임라인의 자료(`row_kind`별 줄). 틀로 못 그리므로 시트로 주고, 그림이 필요하면 화면 앱의 `PmsDeliveryTimeline`이 그린다.
"""

from __future__ import annotations

import calendar
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name

from ..sy.access import visible_projects
from . import due
from .common import TaskIndex, cd, task_label
from .mat_alert import unit_label
from .models import MfDelivItem, MfShipment, MfUnit

TONES = {"예정": "gray", "주의": "yellow", "위험": "red", "지연": "red", "준수": "green", "지연납품": "orange"}
SHIP_STAGE = "출하·납품"


def _truthy(v) -> bool:
    return v not in (None, "", False, 0, "0", "false", "False")


def months_back(d: date, n: int) -> date:
    y, m = d.year, d.month - n
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def months_fwd(d: date, n: int) -> date:
    y, m = d.year, d.month + n
    while m > 12:
        y, m = y + 1, m - 12
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def default_otd_period(today: date) -> tuple[date, date]:
    """05-10·06 대시보드 카드의 기본 기간: 최근 12개월 = 11개월 전 1일 ~ 오늘(7.7절)."""
    first = months_back(today.replace(day=1), 11)
    return first, today


def scope_units(s: Session, user_seq: int, cond: dict) -> list[tuple[MfUnit, object]]:
    """보이는 프로젝트의 호기와 프로젝트. 조건: `pjt_seq`, `biz_unit_seq`(01 사업부 → ERP 사업단위 코드), `cust_q`(매출처 코드·이름 일부), `mine_only`(참여 중인 프로젝트만)."""
    from ..pj.models import PjProject, PjTeam
    from ..sy.models import SyBizUnit

    q = select(MfUnit, PjProject).join(PjProject, PjProject.pjt_seq == MfUnit.pjt_seq).where(MfUnit.pjt_seq.in_(visible_projects(s, user_seq)))
    if cond.get("pjt_seq"):
        q = q.where(MfUnit.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("biz_unit_seq"):
        bu = s.get(SyBizUnit, int(cond["biz_unit_seq"]))
        q = q.where(PjProject.biz_unit_cd == (bu.biz_unit_cd if bu else "-"))
    if (cond.get("cust_q") or "").strip():
        t = cond["cust_q"].strip()
        q = q.where((PjProject.cust_cd.contains(t)) | (PjProject.cust_name.contains(t)))
    if _truthy(cond.get("mine_only")):
        q = q.where(MfUnit.pjt_seq.in_(select(PjTeam.pjt_seq).where(PjTeam.user_seq == user_seq, PjTeam.is_active.is_(True))))
    return [(u, p) for u, p in s.execute(q.order_by(PjProject.erp_pjt_no, MfUnit.unit_order, MfUnit.unit_seq)).all()]


def _float_text(n: int | None) -> str:
    return "" if n is None else f"{n:+d}일"


def unit_rows(s: Session, pairs: list[tuple[MfUnit, object]], *, date_from: date, date_to: date, base_date: date | None = None, due_base: str | None = None) -> list[dict]:
    """호기 줄. 기간·기준일·기준 납기는 `준수율 셈 대상`(7.7절)에만 쓰인다(어느 호기를 보일지는 부른 쪽이 정한다)."""
    if not pairs:
        return []
    from . import module
    from ..pj.models import WbStage

    base = base_date or min(date_to, clock.today())
    pids = sorted({u.pjt_seq for u, _ in pairs})
    counted = {r["unit"].unit_seq: r for r in due.otd_units(s, date_from=date_from, date_to=date_to, base_date=base, pjt_seqs=pids, due_base=due_base)}
    fcs = {pid: due.forecasts(s, pid) for pid in pids}
    stage_names = {st.stage_seq: st.stage_name for st in s.scalars(select(WbStage))}
    idx = TaskIndex(s, pids)
    out = []
    for u, p in pairs:
        f = fcs[u.pjt_seq].get(u.unit_seq) or {}
        c = counted.get(u.unit_seq) or {}
        shipped = u.ship_status == "Y"
        judge = code_name(u.due_judge_cd, session=s) if u.due_judge_cd else None
        base_due = c.get("base_due")
        flt = f.get("due_float")
        cur = idx.by_seq.get(p.current_stage_task_seq) if p.current_stage_task_seq else None
        ms_task = idx.get(f.get("task_key"))
        diff = ((u.deliv_date - base_due).days if (shipped and u.deliv_date and base_due) else (-flt if (not shipped and flt is not None) else None))
        out.append({
            "unit_seq": u.unit_seq, "pjt_seq": u.pjt_seq, "pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "cust_name": p.cust_name,
            "erp_unit_no": u.erp_unit_no, "unit_name": u.unit_name, "unit_text": unit_label(u), "ship_status": "납품" if shipped else "미납품",
            "orig_deliv_date": u.orig_deliv_date, "deliv_plan_date": u.deliv_plan_date, "base_due_date": base_due,
            "fc_ship_date": f.get("fc_to"), "float_days": flt, "float_text": _float_text(flt), "ship_ms_key": f.get("task_key"),
            "ship_ms_text": task_label(ms_task) if ms_task is not None else "출하 마일스톤 없음", "forecast_at": f.get("forecast_at"),
            "deliv_date": u.deliv_date, "diff_days": diff, "due_judge_cd": u.due_judge_cd, "due_judge": judge, "judged_at": u.judged_at,
            "counted": "○" if c.get("counted") else "—", "otd_outcome": c.get("outcome"), "deliv_inv_no": u.deliv_inv_no,
            "module_text": module.counts(s, unit_seq=u.unit_seq)["text"], "stage_name": stage_names.get(cur.stage_seq) if cur is not None and cur.stage_seq else None,
        })
    return out


def filter_units(rows: list[dict], cond: dict, *, today: date) -> list[dict]:
    """05-09의 조건(미납품만·납품예정일 기간·납기 판정·카드)과 같은 모양. 카드 `month` = 이번 달 납품 예정(미납품), `done` = 납품 완료."""
    out = rows
    card = cond.get("card") or ""
    if cond.get("judge_cd"):
        out = [r for r in out if r["due_judge_cd"] == cond["judge_cd"]]
    if card == "month":
        out = [r for r in out if r["ship_status"] == "미납품" and r["deliv_plan_date"] and r["deliv_plan_date"].year == today.year and r["deliv_plan_date"].month == today.month]
    elif card == "done":
        out = [r for r in out if r["ship_status"] == "납품"]
    if _truthy(cond.get("only_open")):
        out = [r for r in out if r["ship_status"] == "미납품"]
    return out


def card_counts(rows: list[dict], *, today: date) -> dict:
    """5.9절 배지·5.10절 카드: 미납품 호기의 판정별 수, 이번 달 납품 예정(미납품), 납품 완료."""
    open_ = [r for r in rows if r["ship_status"] == "미납품"]
    by = lambda name: sum(1 for r in open_ if r["due_judge"] == name)  # noqa: E731
    return {"plan": by("예정"), "caution": by("주의"), "risk": by("위험"), "delay": by("지연"),
            "month": sum(1 for r in open_ if r["deliv_plan_date"] and (r["deliv_plan_date"].year, r["deliv_plan_date"].month) == (today.year, today.month)),
            "done": sum(1 for r in rows if r["ship_status"] == "납품")}


def deliv_rows(s: Session, pjt_seqs: list[int], unit_seqs: set[int] | None = None) -> list[dict]:
    """5.10절 `납품품목`(ERP `pj_deliv_item`의 열). 매출대상외 행도 보인다(준수율에는 쓰지 않는다). 다음 차수에서 오지 않은 행(`is_gone`)은 뺀다."""
    if not pjt_seqs:
        return []
    from ..pj.models import PjProject

    pjs = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(pjt_seqs)))}
    units = {u.unit_seq: u for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq.in_(pjt_seqs)))}
    q = select(MfDelivItem).where(MfDelivItem.pjt_seq.in_(pjt_seqs), MfDelivItem.is_gone.is_(False)).order_by(MfDelivItem.pjt_seq, MfDelivItem.unit_seq, MfDelivItem.erp_serl)
    out = []
    for r in s.scalars(q):
        if unit_seqs is not None and r.unit_seq is not None and r.unit_seq not in unit_seqs:
            continue
        p, u = pjs.get(r.pjt_seq), units.get(r.unit_seq)
        out.append({"deliv_seq": r.deliv_seq, "pjt_seq": r.pjt_seq, "pjt_no": p.erp_pjt_no if p else None, "pjt_name": p.pjt_name if p else None,
                    "erp_unit_no": u.erp_unit_no if u else None, "deliv_kind_name": r.deliv_kind_name, "item_no": r.item_no, "item_name": r.item_name, "spec": r.spec,
                    "qty_unit": r.qty_unit, "qty": r.qty, "delivered_qty": r.delivered_qty, "remain_qty": (r.qty or 0) - (r.delivered_qty or 0),
                    "deliv_plan_date": r.deliv_plan_date, "last_deliv_date": r.last_deliv_date, "non_sales_yn": bool(r.non_sales_yn)})
    return out


def ship_rows(s: Session, pjt_seqs: list[int]) -> list[dict]:
    """5.10절 `출하 실적`: IF-PMS-09 수신 기록 전체(최근 수신이 위)."""
    if not pjt_seqs:
        return []
    from ..pj.models import PjProject

    pjs = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(pjt_seqs)))}
    units = {u.unit_seq: u for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq.in_(pjt_seqs)))}
    cancel = cd(s, "5009", "출고취소")
    out = []
    for r in s.scalars(select(MfShipment).where(MfShipment.pjt_seq.in_(pjt_seqs)).order_by(MfShipment.recv_at.desc(), MfShipment.ship_seq.desc())):
        p, u = pjs.get(r.pjt_seq), units.get(r.unit_seq)
        out.append({"ship_seq": r.ship_seq, "pjt_seq": r.pjt_seq, "recv_at": r.recv_at, "inv_no": r.inv_no, "inv_serl": r.inv_serl, "ship_kind": code_name(r.ship_kind_cd, session=s),
                    "is_cancel": r.ship_kind_cd == cancel, "deliv_date": r.deliv_date, "pjt_no": p.erp_pjt_no if p else None, "pjt_name": p.pjt_name if p else None,
                    "erp_unit_no": u.erp_unit_no if u else None, "item_name": r.item_name, "qty": r.qty})
    return out


def timeline_rows(s: Session, unit_rows_: list[dict]) -> list[dict]:
    """5.9절 오른쪽 타임라인의 줄. 호기 한 줄마다 `row_kind`별로:
    `bar`(출하·납품 STAGE의 그 호기 작업: `plan_from`·`plan_to` 계획, `fc_from`·`fc_to` 예상(빗금), `is_milestone`), `due`(납기 MM-DD, 현재 납품예정일), `orig_due`(최초와 다를 때 흐린 표식),
    `forecast`(◆ 예상 출하일, `tone` 주의 노랑·위험 빨강), `gate`(그 호기 작업이 속한 STAGE의 게이트 `GR④` 등, `state`는 04의 게이트 상태), `deliv`(✔ 납품일).
    모든 줄에 `unit_seq`·`pjt_seq`, 날짜는 `at`(표식) 또는 `plan_from`~`plan_to`(막대), `label`, `tone`(회색·노랑·빨강·초록·주황)이 있다."""
    if not unit_rows_:
        return []
    from ..pj.models import WbStage

    pids = sorted({r["pjt_seq"] for r in unit_rows_})
    idx = TaskIndex(s, pids)
    stage_seq = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == SHIP_STAGE))
    stages = {st.stage_seq: st for st in s.scalars(select(WbStage))}
    gates: dict[int, dict] = {}
    try:
        from ..gr import services as gr

        for pid in pids:
            for g in gr.gate_of_task(s, pjt_seq=pid)["gates"]:
                gates[(pid, g["stage_seq"])] = g
    except ImportError:
        pass
    out: list[dict] = []
    for r in unit_rows_:
        base = {"unit_seq": r["unit_seq"], "pjt_seq": r["pjt_seq"], "erp_unit_no": r["erp_unit_no"]}
        tone = TONES.get(r["due_judge"], "gray")
        tasks = [t for t in idx.rows if t.unit_seq == r["unit_seq"]]
        for t in tasks:
            if stage_seq is not None and idx.stage_of(t) == stage_seq:
                out.append({**base, "row_kind": "bar", "label": task_label(t), "task_key": t.task_key, "task_seq": t.task_seq, "plan_from": t.plan_from, "plan_to": t.plan_to, "fc_from": t.fc_from,
                            "fc_to": t.fc_to, "is_milestone": bool(t.is_milestone), "at": None, "tone": tone, "state": None})
        if r["deliv_plan_date"]:
            out.append({**base, "row_kind": "due", "label": f"납기 {r['deliv_plan_date']:%m-%d}", "at": r["deliv_plan_date"], "tone": "gray", "state": None})
        if r["orig_deliv_date"] and r["orig_deliv_date"] != r["deliv_plan_date"]:
            out.append({**base, "row_kind": "orig_due", "label": f"최초 {r['orig_deliv_date']:%m-%d}", "at": r["orig_deliv_date"], "tone": "faint", "state": None})
        if r["fc_ship_date"] and r["ship_status"] == "미납품":
            out.append({**base, "row_kind": "forecast", "label": f"예상 출하 {r['fc_ship_date']:%m-%d} ({r['float_text']})", "at": r["fc_ship_date"], "tone": tone, "state": r["due_judge"]})
        seen = set()
        for t in tasks:
            sid = idx.stage_of(t)
            g = gates.get((r["pjt_seq"], sid))
            if g is not None and sid not in seen:
                seen.add(sid)
                st = stages.get(sid)
                out.append({**base, "row_kind": "gate", "label": g["gate_code"] if not st else st.gate_code, "at": g.get("plan_to"), "tone": "gray", "state": g.get("status_name")})
        if r["deliv_date"]:
            out.append({**base, "row_kind": "deliv", "label": f"✔ {r['deliv_date']:%m-%d}", "at": r["deliv_date"], "tone": "green", "state": r["due_judge"]})
    return out


def month_bounds(today: date) -> tuple[date, date]:
    return today.replace(day=1), today.replace(day=calendar.monthrange(today.year, today.month)[1])


def default_schedule_range(today: date) -> tuple[date, date]:
    """05-09 `납품예정일` 기본: 오늘 −1개월 ~ +12개월."""
    return months_back(today, 1), months_fwd(today, 12)


