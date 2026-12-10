"""IF-PMS-06 제작 실적 수신 (PMS 03 7.12절, 9.1절).

본문(ERP 구현, 2026-12-09): `{erp_pjt_no, sec_grade, data_origin, rows: [{task_key, notice_no, act_from, act_to, rate_raw, wo_done, wo_total, wo_rework,
last_result_at}]}`. `rate_raw`는 0~1 소수 문자열(`"0.75"`)이고 7.12절 규칙대로 ×100 한 뒤 내려 정수 %로 바꾼다(0~1이 아닌 값은 이미 %로 보고 그대로).
`sec_grade`·`data_origin`은 정수인데 PMS는 프로젝트의 등급·출처를 따르므로 읽지 않는다.

한 요청에 여러 작업이 와도 작업마다 따로 처리하고 오류·경고는 `errors[]`·`warnings[]`(`{task_key, code, message}`)에 담는다. 프로젝트가 아직 없으면
`{"result": "hold", "hold_reason": "프로젝트 없음 번호"}`를 돌려주고 `interfaces/actuals.py`가 01 `hold_inbound`로 바꾼다.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Invalid

from ..pj.models import PjProject, WbTask
from ..sy.services import system_user
from . import actual
from .common import cd, is_gate_task, is_leaf_alone, nm, pjt_params, project_of, title_of
from .models import WkActualReq, WkErpActual


def to_rate(raw: Decimal, done: int | None, total: int | None) -> int:
    """완료율 제안값 → 정수 %: 0~1이면 ×100, 그 뒤 내림. 100은 모든 작업지시가 끝났을 때만(그 밖에는 99)."""
    v = raw * 100 if Decimal(0) <= raw <= Decimal(1) else raw
    n = max(0, min(100, int(math.floor(v))))
    if n >= 100 and total and (done or 0) < total:
        n = 99
    return n


def _d(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _dt(v) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _basis(done, total, rework) -> str:
    base = f"작업지시 {total or 0}건 중 {done or 0}건 완료"
    return base + (f" (재작업지시 {rework}건 제외)" if rework else "")


def receive_actuals(s: Session, *, body: dict[str, Any], if_request_id: str) -> dict[str, Any]:
    if not isinstance(body, dict) or not body.get("erp_pjt_no"):
        raise Invalid("프로젝트번호(erp_pjt_no)가 없습니다.")
    rows = body.get("rows")
    if not isinstance(rows, list):
        raise Invalid("실적 목록(rows)이 올바르지 않습니다.")
    no = str(body["erp_pjt_no"])
    p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == no)).first()
    if p is None:
        return {"result": "hold", "hold_reason": f"프로젝트 없음 {no}", "processed": 0, "errors": [], "warnings": [], "skipped": 0}
    out = {"result": "ok", "processed": 0, "errors": [], "warnings": [], "skipped": 0}
    for r in rows:
        key = str((r or {}).get("task_key") or "")
        try:
            with s.begin_nested():
                res = _one(s, p, no, r, if_request_id)
        except Invalid as e:
            out["errors"].append({"task_key": key, "code": "invalid", "message": e.message})
            continue
        if res.get("error"):
            out["errors"].append({"task_key": key, "code": res["error"][0], "message": res["error"][1]})
        elif res.get("warn"):
            out["warnings"].append({"task_key": key, "code": res["warn"][0], "message": res["warn"][1]})
            out["processed"] += 1
        elif res.get("skip"):
            out["skipped"] += 1
        else:
            out["processed"] += 1
    return out


def _one(s: Session, p: PjProject, no: str, r: dict, rid: str) -> dict:
    if not isinstance(r, dict) or not r.get("task_key"):
        raise Invalid("작업 키(task_key)가 없습니다.")
    key = str(r["task_key"])
    t = s.scalars(select(WbTask).where(WbTask.task_key == key, WbTask.pjt_seq == p.pjt_seq)).first()
    if t is None:
        return {"error": ("task_not_found", "작업 키 없음")}
    if not is_leaf_alone(s, t):
        return {"error": ("not_leaf", "말단 작업 아님")}
    try:
        notice = int(r["notice_no"])
        raw = Decimal(str(r["rate_raw"]))
        af, at = _d(r.get("act_from")), _d(r.get("act_to"))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise Invalid("통지 순번(notice_no)·완료율 제안값(rate_raw)·날짜 형식이 올바르지 않습니다.") from None
    last = s.scalar(select(func.max(WkErpActual.notice_no)).where(WkErpActual.erp_pjt_no == no, WkErpActual.task_key == key))
    if last is not None and notice <= last:
        return {"skip": True}  # 무시(순번): 같은 키의 행을 또 쓸 수 없어 기록을 남기지 않는다
    done, total, rework = (r.get("wo_done"), r.get("wo_total"), r.get("wo_rework"))
    rate = to_rate(raw, done, total)
    rec = WkErpActual(if_request_id=if_request_id_of(rid), erp_pjt_no=no, pjt_seq=p.pjt_seq, task_key=key, task_seq=t.task_seq, notice_no=notice,
                      act_from=af, act_to=at, rate_raw=raw, rate=rate, wo_done=done, wo_total=total, wo_rework=rework,
                      last_result_at=_dt(r.get("last_result_at")), result_cd="오류", recv_at=clock.now())
    s.add(rec)
    s.flush()
    if t.done_rate is not None and t.done_rate >= 100:
        rec.result_cd, rec.result_text = "무시(완료 작업)", "완료된 작업입니다."
        return {"warn": ("ignored_done", "무시(완료 작업)")}
    if is_gate_task(s, t.task_seq):
        rec.result_cd, rec.result_text = "무시(게이트 작업)", "게이트 작업은 04의 판정으로만 완료됩니다."
        return {"warn": ("ignored_gate", "무시(게이트 작업)")}
    # 값 정리(7.1절과 맞춘다): 완료일은 100일 때만, 100이면 완료일 필요, 완료율이 0보다 크면 시작일 필요
    day = (rec.last_result_at or clock.now()).date()
    if rate < 100:
        at = None
    elif at is None:
        at = day
    if rate > 0 and af is None:
        af = t.act_from or day
    basis = _basis(done, total, rework)
    text = f"ERP 제작 실적 (통지 {notice}): 작업지시 {total or 0}건 중 {done or 0}건 완료"
    sysu = system_user("시스템(ERP)", session=s)
    doing = actual._doing(s, t.task_seq)
    if doing is None:
        pm = p.pm_user_seq
        if pm is None:
            rec.result_text = "PM이 없어 승인자를 정할 수 없습니다."
            return {"error": ("no_approver", rec.result_text)}
        br = actual._approved_rate(t)
        req = WkActualReq(pjt_seq=p.pjt_seq, task_seq=t.task_seq, task_key=key, source_cd=cd(s, "3040", "ERP 제작 실적"),
                          req_status_cd=cd(s, "3030", "진행중"), requester_seq=sysu, approver_seq=pm, before_from=t.act_from, before_to=t.act_to,
                          before_rate=br, act_from=af, act_to=at, rate=rate, rate_down_yn=rate < br,
                          before_text=f"마지막 승인 값: {actual._values_text(t.act_from, t.act_to, br)}", after_text=text,
                          erp_actual_seq=rec.erp_actual_seq, erp_from=af, erp_to=at, erp_rate=rate, erp_basis=basis, req_at=clock.now())
        s.add(req)
        s.flush()
        actual._log(s, req, t.task_seq, "ERP 수신", sysu, None, req.req_status_cd, comment=text, values=(af, at, rate))
        rec.result_cd, rec.req_seq = "요청 생성", req.req_seq
    elif doing.source_cd == cd(s, "3040", "ERP 제작 실적"):
        br = actual._approved_rate(t)
        doing.act_from, doing.act_to, doing.rate, doing.rate_down_yn = af, at, rate, rate < br
        doing.after_text, doing.erp_actual_seq, doing.erp_from, doing.erp_to, doing.erp_rate, doing.erp_basis = text, rec.erp_actual_seq, af, at, rate, basis
        s.flush()
        actual._log(s, doing, t.task_seq, "ERP 갱신", sysu, doing.req_status_cd, doing.req_status_cd, comment=text, values=(af, at, rate))
        rec.result_cd, rec.req_seq, req = "요청 갱신", doing.req_seq, doing
    else:
        doing.erp_actual_seq, doing.erp_from, doing.erp_to, doing.erp_rate, doing.erp_basis = rec.erp_actual_seq, af, at, rate, basis
        s.flush()
        actual._log(s, doing, t.task_seq, "ERP 갱신", sysu, doing.req_status_cd, doing.req_status_cd, comment=f"ERP 제안으로 붙임: {text}", values=(af, at, rate))
        rec.result_cd, rec.req_seq, req = "담당자 요청에 붙임", doing.req_seq, doing
    s.flush()
    actual._notify_request(s, req, t, p, [req.approver_seq], dedup=t.task_key)
    return {}


def if_request_id_of(rid: str | None) -> str | None:
    return (rid or None) and str(rid)[:36]
