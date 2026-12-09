"""매일 집계 `rp_daily_snapshot`의 본문 (PMS 06 7.1절, 4.3절, 3.5절). 예약 작업(`jobs/daily.py`)과 `services.rp_daily_snapshot`이 부른다.

```
① 실적공수 다시 잇기(`labor.relink_labor`) → ② 대상 프로젝트(02 `list_projects`) → ③ 프로젝트마다 한 행 `rp_pjt_daily`(+호기 `rp_unit_daily`)
→ ④ 조기 경보 판정(`warning.apply`) → ⑤ 새로 생기거나 상으로 오른 경보에 `RP_EW_HIGH` → ⑥ 보관 기간 정리
```

- 다른 문서의 값은 그 문서의 처리를 부른다(1.3절). 계산은 다시 하지 않는다. 처리가 `@pending` 기본값(0·빈 목록·None)을 주면 그 값을 그대로 옮긴다.
- 다른 모듈의 처리는 함수 안에서 늦게 import하고 `모듈.처리(...)`로 불러 시험에서 끼워 넣을 수 있게 한다.
- 프로젝트 하나의 실패(예외)는 그 프로젝트만 건너뛰고(세이브포인트) 나머지를 계속한다. 실패는 `rp_batch_run.err_msg`와 반환의 `warnings`에 남긴다.
  전체가 무너지면(대상 목록을 못 읽는 등) 그 기준일의 스냅샷·호기 행을 모두 지우고 `실패`로 남긴다(4.3절).
- 같은 기준일을 다시 돌리면 그 기준일의 `rp_pjt_daily`·`rp_unit_daily` 행을 지우고 다시 쓴다(7.1절 5). 경보 행은 지우지 않고 같은 경보로 이어 간다(4.4절).
- 호기 스냅샷 `rp_unit_daily`는 설계서 6.4절에서 2차지만 이 묶음의 지시로 같이 쓴다(05의 매일 판정은 그날 값만 남는다).
- 반환: `{run_seq, base_date, status(완료·실패), pjt_cnt, ew_new_cnt, ew_resolved_cnt, err_msg, warnings: [글], ew_notified_cnt, unit_cnt}`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from . import costcalc as cc
from . import scurve, warning
from .models import RpBatchRun, RpPjtDaily, RpUnitDaily

TASK_NAME = "rp_daily_snapshot"
UNSHIPPED_BAD = ("위험", "지연")


def _dec1(v) -> Decimal | None:
    return None if v is None else Decimal(str(round(float(v), 1)))


def _cfg(s: Session, key: str, default):
    from ..sy.services import config

    return config(key, default, session=s)


def _prereq_failed(s: Session, base: date) -> list[str]:
    """01 선행 대기 실행기의 `prereq_state`로 오늘 실패한 선행 배치 이름(3.5절). 작업 행이 없거나 읽지 못하면 빈 목록."""
    try:
        from ..sy.models import SyJob
        from ..sy.runner import prereq_state

        job = s.scalars(select(SyJob).where(SyJob.task_name == TASK_NAME)).first()
        if job is None:
            return []
        return list(prereq_state(s, job, base)[1])
    except Exception:  # noqa: BLE001  안내 문구일 뿐이라 읽지 못해도 집계는 돈다
        return []


def targets(s: Session, base: date) -> list[dict[str, Any]]:
    """대상 프로젝트(6.4절): 기준일에 종료되지 않은 것(홀드 포함) + 기준일이 속한 해에 종료한 것. 02 `list_projects`의 머리에 종료일을 붙여 준다."""
    from ..pj import services as pj
    from ..pj.models import PjProject, PjStatusHist

    done_cd = code("2001", "종료", session=s)
    out = []
    for p in pj.list_projects(s, base_date=base) or []:
        closed = None
        if p.get("status_cd") == done_cd:
            row = s.get(PjProject, p["pjt_seq"])
            if row is not None and row.closed_at is not None:
                closed = row.closed_at.date()
            else:  # 종료일이 없으면 상태 이력에서 종료가 시작된 날
                h = s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p["pjt_seq"], PjStatusHist.to_status_cd == done_cd)
                              .order_by(PjStatusHist.changed_at.desc())).first()
                closed = h.changed_at.date() if h else None
            if closed is not None and closed.year != base.year:
                continue
        out.append({**p, "closed_date": closed})
    return out


def collect(s: Session, p: dict[str, Any], base: date) -> dict[str, Any]:
    """프로젝트 한 개의 스냅샷 칸(`cols`)과 경보 판정에 쓸 원자료(`raw`). 값이 없으면 0·None."""
    from pms.modules.gr import services as gr
    from pms.modules.mf import services as mf
    from pms.modules.wk import services as wk

    from ..sy.models import SyBizUnit
    from . import services as rp

    pid = p["pjt_seq"]
    biz = s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == p["biz_unit_cd"])).first() if p.get("biz_unit_cd") else None
    cols: dict[str, Any] = {"pjt_seq": pid, "biz_unit_seq": biz.biz_unit_seq if biz else None, "dept_seq": p.get("resp_dept_seq"),
                            "pm_user_seq": p.get("pm_user_seq"), "pmo_user_seq": p.get("pmo_user_seq"), "type_seq": p.get("type_seq"),
                            "sec_grade": p["sec_grade_cd"], "status_cd": p["status_cd"], "closed_date": p.get("closed_date"),
                            "cur_stage_task_seq": p.get("current_stage_task_seq")}
    # 03 지연 판정 (위아래 두 %): 판정 줄이 없으면 칸을 비운다
    dl = wk.wk_project_delay_get(s, pjt_seq=pid, base_date=base) or {}
    if dl.get("found"):
        cols.update(baseline_no=dl.get("baseline_no"), progress_plan=_dec1(dl.get("base_plan_rate")), progress_cur_plan=_dec1(dl.get("cur_plan_rate")),
                    progress_act=_dec1(dl.get("rate")), delay_judge_cd=dl.get("judge_cd"))
    # 7.7절 일정 차이: 03이 판정에 쓴 기준선, 실적 진척률
    cols["sched_gap_days"] = scurve.sched_gap_days(s, pjt_seq=pid, base_date=base, baseline_no=dl.get("baseline_no") if dl.get("found") else None,
                                                   actual_rate=dl.get("rate") if dl.get("found") else None, plan_from=p.get("plan_from"),
                                                   plan_to=p.get("plan_to"))
    # 03 작업 수·지연·Over-run·Catch-Up
    tc = wk.wk_task_counts(s, pjt_seq=pid, base_date=base) or {}
    cols.update(task_total=tc.get("leaf_total", 0), task_wait=tc.get("todo_cnt", 0), task_doing=tc.get("doing_cnt", 0), task_delay=tc.get("delay_cnt", 0),
                task_done=tc.get("done_cnt", 0))
    delays = wk.wk_delay_tasks(s, pjt_seq=pid, base_date=base) or []
    cols["max_delay_days"] = max([int(t.get("delay_days") or 0) for t in delays if t.get("status") == "지연"], default=0)
    # Over-run은 03이 판정 줄에 센 값(열린 것: 계획반영까지)을 옮긴다. 4.7절 견본(계획반영 Over-run 1건이 1·2주 이상 1로 보인다)과 맞는다
    cols["overrun_cnt"], cols["overrun_2w_cnt"] = int(dl.get("open_overrun_cnt") or 0), int(dl.get("overrun_2w_cnt") or 0)
    cols["catchup_no"] = _active_catchup(s, pid)
    # 04 게이트·이슈·리스크
    gs = gr.gate_summary(s, as_of=base, pjt_seqs=[pid]) or {}
    cur = next((g for g in gs.get("current_gates") or [] if g.get("pjt_seq") == pid), None)
    cols.update(cur_gate_code=cur.get("gate_code") if cur else None, gate_status_cd=cur.get("status_cd") if cur else None)
    isum = gr.issue_summary(s, pjt_seq=pid, as_of=base) or {}
    cols.update(issue_open=int(isum.get("open_count") or 0), issue_urgent=int(isum.get("urgent_open_count") or 0))
    rsum = gr.risk_summary(s, pjt_seqs=[pid]) or {}
    cols["risk_attn"] = int(rsum.get("attention_count") or 0)
    # 05 NCR·모듈·납기
    ncr_cnt = (mf.open_ncr_count(s, pjt_seq=pid) or {}).get("total") or 0
    mc = mf.module_counts(s, pjt_seq=pid) or {}
    cols.update(ncr_open=int(ncr_cnt), module_done=int(mc.get("done_cnt") or 0), module_total=int(mc.get("total_cnt") or 0))
    due = mf.unit_due_status(s, pjt_seqs=[pid], base_date=base) or {}
    units = [u for u in (due.get("units") or []) if u.get("pjt_seq", pid) == pid]
    todo = [u for u in units if u.get("ship_status") != "Y" and not u.get("deliv_date")]
    dated = sorted((u for u in todo if u.get("due_date")), key=lambda u: (u["due_date"], u.get("unit_seq") or 0))
    if dated:
        cols.update(next_due_date=dated[0]["due_date"], next_due_unit_seq=dated[0].get("unit_seq"))
    else:  # 모두 출하했으면 마지막 납품일(5.1 구역 K)
        shipped = sorted((u for u in units if u.get("deliv_date")), key=lambda u: (u["deliv_date"], u.get("unit_seq") or 0))
        if shipped:
            cols.update(next_due_date=shipped[-1]["deliv_date"], next_due_unit_seq=shipped[-1].get("unit_seq"))
    cols["due_risk_unit_cnt"] = sum(1 for u in todo if u.get("judge") in UNSHIPPED_BAD)
    # 06 실적공수·비용 (집계는 시스템이 쓰는 값이라 `CT_VIEW`를 보지 않는다. 보여 줄 때 가린다: 7.12절)
    cols["act_mh"] = Decimal(str(round(float(rp.rs_pjt_mh(s, pjt_seq=pid, base_date=base).get("mh_total") or 0), 1)))
    ym = base.strftime("%Y%m")
    accts = cc.account_rows(s, pid, ym)
    t = cc.summarize(accts, cc.month_status(s, pid, None, ym))
    cols.update(budget_amt=t["budget_total"], appro_cum=t["appro_cum"], cost_cum=t["cost_cum"], has_provisional=bool(t["has_provisional"]),
                low_bal_cnt=t["low_bal_cnt"], over_budget_cnt=t["over_budget_cnt"])
    raw = {"units": units, "delays": delays, "issues": isum, "accts": accts}
    return {"cols": cols, "raw": raw}


def _active_catchup(s: Session, pjt_seq: int) -> str | None:
    """진행 중인 03 Catch-Up Plan의 번호(가장 늦은 것). 03 테이블을 읽기만 한다."""
    from ..wk.models import WkCatchup

    c = s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == pjt_seq, WkCatchup.status_cd == code("3090", "진행", session=s))
                  .order_by(WkCatchup.catchup_seq.desc())).first()
    return c.catchup_no if c else None


def _unit_rows(s: Session, run: RpBatchRun, base: date, units: list[dict[str, Any]]) -> int:
    n = 0
    for u in units:
        if not u.get("due_date") or not u.get("judge_cd") or not u.get("unit_seq"):
            continue
        s.add(RpUnitDaily(base_date=base, pjt_seq=u["pjt_seq"], unit_seq=u["unit_seq"], deliv_plan_date=u["due_date"], exp_ship_date=u.get("fc_ship_date"),
                          float_days=u.get("float_days"), due_judge_cd=u["judge_cd"], ship_status=(u.get("ship_status") or "N")[:1]))
        n += 1
    return n


def _purge_keep_first(s: Session, base: date) -> int:
    """`RP_KEEP_YEARS`년 전보다 오래된 일별 스냅샷 가운데 매월 1일이 아닌 행을 지운다(6.4절 보관)."""
    years = int(_cfg(s, "RP_KEEP_YEARS", 3))
    try:
        edge = base.replace(year=base.year - years)
    except ValueError:
        edge = base.replace(year=base.year - years, day=28)
    n = 0
    for model in (RpPjtDaily, RpUnitDaily):
        key = model.snap_seq if model is RpPjtDaily else model.unit_snap_seq
        ids = [i for i, d in s.execute(select(key, model.base_date).where(model.base_date < edge)) if d.day != 1]
        for i in range(0, len(ids), 500):
            s.execute(delete(model).where(key.in_(ids[i:i + 500])))
        n += len(ids)
    return n


def run(s: Session, *, base_date: date | None = None, run_kind: str = "정기", run_by: int | None = None) -> dict[str, Any]:
    """`services.rp_daily_snapshot`의 본문. 부른 쪽 트랜잭션 안에서 돈다(커밋하지 않는다)."""
    base = base_date or clock.today()
    now = clock.now()
    run_row = RpBatchRun(batch_name=TASK_NAME, base_date=base, run_kind_cd=code("6005", run_kind, session=s), status_cd=code("6004", "실행중", session=s),
                         started_at=now, run_by=run_by if run_kind == "수동" else None, pjt_cnt=0, ew_new_cnt=0, ew_resolved_cnt=0)
    s.add(run_row)
    s.flush()
    warns: list[str] = []
    failed = _prereq_failed(s, base)
    if failed:
        warns.append("앞 배치 실패: " + ", ".join(failed))
    pjt_cnt = unit_cnt = new_cnt = res_cnt = notified = 0
    try:
        with s.begin_nested():
            # 같은 기준일의 지난 행을 지우고 다시 쓴다(7.1절 5)
            s.execute(delete(RpPjtDaily).where(RpPjtDaily.base_date == base))
            s.execute(delete(RpUnitDaily).where(RpUnitDaily.base_date == base))
            s.flush()
            from . import labor

            labor.relink_labor(s)  # ① 같은 사번의 빈 `user_seq` 등을 다시 잇는다
            projects = targets(s, base)
            inputs: dict[int, dict[str, Any]] = {}
            for p in projects:
                try:
                    with s.begin_nested():
                        got = collect(s, p, base)
                        s.add(RpPjtDaily(base_date=base, run_seq=run_row.run_seq, **got["cols"]))
                        unit_cnt += _unit_rows(s, run_row, base, got["raw"]["units"])
                        s.flush()
                        inputs[p["pjt_seq"]] = {"p": p, **got}
                        pjt_cnt += 1
                except Exception as e:  # noqa: BLE001  프로젝트 하나의 실패는 나머지를 막지 않는다
                    warns.append(f"{p.get('erp_pjt_no') or p['pjt_seq']}: {type(e).__name__}: {e}"[:200])
            # ④ 조기 경보 판정(프로젝트마다. 실패한 프로젝트의 기존 경보는 건드리지 않는다)
            pending_notify: list[Any] = []
            for pid, inp in inputs.items():
                try:
                    with s.begin_nested():
                        r = warning.apply(s, p=inp["p"], base=base, raw=inp["raw"])
                        new_cnt += r["new"]
                        res_cnt += r["resolved"]
                        pending_notify += r["notify"]
                        snap = s.scalars(select(RpPjtDaily).where(RpPjtDaily.base_date == base, RpPjtDaily.pjt_seq == pid)).one()
                        snap.ew_max_level_cd, snap.ew_cnt = r["max_level_cd"], r["open_cnt"]
                except Exception as e:  # noqa: BLE001
                    warns.append(f"{inp['p'].get('erp_pjt_no') or pid} 경보 판정: {type(e).__name__}: {e}"[:200])
            # 판정 대상에서 빠진 프로젝트(종료로 바뀐 것 등)의 열린 경보도 풀어 준다
            res_cnt += warning.resolve_gone(s, base, keep=set(inputs))
            s.flush()
        # ⑤ 알림 (한 트랜잭션 뒤. 중복 키는 ew_seq라 다시 돌려도 겹치지 않는다)
        notified = warning.notify_high(s, pending_notify, base)
        _purge_keep_first(s, base)
        run_row.status_cd = code("6004", "완료", session=s)
    except Exception as e:  # noqa: BLE001  4.3절: 실패하면 그 기준일 행을 모두 지운다
        s.execute(delete(RpPjtDaily).where(RpPjtDaily.base_date == base))
        s.execute(delete(RpUnitDaily).where(RpUnitDaily.base_date == base))
        run_row.status_cd = code("6004", "실패", session=s)
        warns.append(f"집계 실패: {type(e).__name__}: {e}"[:300])
        pjt_cnt = unit_cnt = new_cnt = res_cnt = notified = 0
    run_row.ended_at = clock.now()
    run_row.pjt_cnt, run_row.ew_new_cnt, run_row.ew_resolved_cnt = pjt_cnt, new_cnt, res_cnt
    run_row.err_msg = ("; ".join(warns))[:1000] if warns else None
    s.flush()
    return {"run_seq": run_row.run_seq, "base_date": base, "status": code_name(run_row.status_cd), "pjt_cnt": pjt_cnt, "ew_new_cnt": new_cnt,
            "ew_resolved_cnt": res_cnt, "err_msg": run_row.err_msg, "warnings": warns, "ew_notified_cnt": notified, "unit_cnt": unit_cnt}


# ---------------------------------------------------------------- 읽기 도우미 (대시보드·리포트가 쓴다)


def last_run(s: Session) -> RpBatchRun | None:
    """가장 최근에 끝난(완료) 집계 실행. 실패한 날은 그 앞 날짜의 완료 실행을 쓴다(5.0절)."""
    return s.scalars(select(RpBatchRun).where(RpBatchRun.batch_name == TASK_NAME, RpBatchRun.status_cd == code("6004", "완료", session=s))
                     .order_by(RpBatchRun.base_date.desc(), RpBatchRun.run_seq.desc())).first()


def run_state(s: Session, today: date | None = None) -> dict[str, Any]:
    """화면 제목 옆 `집계 기준` 표시(5.0절): `{base_date, base_at, failed_today, stale_note, has_snapshot}`.

    `failed_today`: 오늘(또는 기준일 `today`)의 집계가 실패했다 → 바로 전 날짜 스냅샷을 쓰며 `오늘 집계 실패`를 보인다.
    `stale_note`: 오늘 실행의 `err_msg`가 `앞 배치 실패`를 담고 있으면 `일부 어제 값`.
    """
    day = today or clock.today()
    ok = last_run(s)
    todays = s.scalars(select(RpBatchRun).where(RpBatchRun.batch_name == TASK_NAME, RpBatchRun.base_date == day)
                       .order_by(RpBatchRun.run_seq.desc())).first()
    failed = bool(todays is not None and todays.status_cd == code("6004", "실패", session=s))
    stale = bool(todays is not None and todays.err_msg and "앞 배치 실패" in todays.err_msg)
    return {"has_snapshot": ok is not None, "base_date": ok.base_date if ok else None, "base_at": ok.ended_at if ok else None, "failed_today": failed,
            "stale_note": "일부 어제 값" if stale else None, "run_seq": ok.run_seq if ok else None}


def snap_rows(s: Session, base: date, pjt_seqs: set[int] | None = None) -> list[RpPjtDaily]:
    q = select(RpPjtDaily).where(RpPjtDaily.base_date == base)
    rows = list(s.scalars(q.order_by(RpPjtDaily.pjt_seq)))
    return [r for r in rows if pjt_seqs is None or r.pjt_seq in pjt_seqs]


def nearest_snapshot_date(s: Session, day: date, *, after: bool = True) -> date | None:
    """스냅샷이 없는 날은 그 날 이후 가장 가까운 스냅샷을 쓴다(7.1절 6). `after=False`면 그 날 이전 가장 가까운 것."""
    q = select(RpPjtDaily.base_date)
    if after:
        q = q.where(RpPjtDaily.base_date >= day).order_by(RpPjtDaily.base_date)
    else:
        q = q.where(RpPjtDaily.base_date <= day).order_by(RpPjtDaily.base_date.desc())
    return s.scalars(q.limit(1)).first()
