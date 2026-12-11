"""조기 경보 (PMS 06 7.6절 규칙, 4.4절 상태, 3.3절 `RP_EW_HIGH` 알림). 일별 집계(`snapshot.run`)가 프로젝트마다 `apply`를 부른다.

이 파일은 판정 값을 새로 계산하지 않는다. 예상 출하·여유·납기 판정·원인(05 `unit_due_status`), 미결 NCR(`list_ncr`), 조달 경고(`list_mat`), Over-run·Catch-Up(03 `wk_delay_tasks`),
GR 블로커(04 `issue_summary`), 예산 잔액(`costcalc`)이 준 결과에 등급과 문장을 붙인다.

| 규칙 | 같은 경보로 보는 키(`ident`) | 등급 |
|---|---|---|
| 6001001 호기 납기 위험 | 호기 | 지연 상, 위험 상(지연 일수 ≥ `RP_EW_HIGH_OVER_DAYS` 또는 납기까지 ≤ `RP_EW_HIGH_LEFT_DAYS`)·그 밖 중, 주의 하 |
| 6001002 납기 임박 미결 NCR | NCR 번호 | 납기까지 ≤ 14일 상, 그 밖 중(`RP_EW_NCR_DAYS` 이내만) |
| 6001003 자재가 작업 시작을 막음 | 호기·소요 작업·근거(품목이 같으면 발주번호가 바뀌어도 이어짐). 같은 발주의 자재 줄들은 하나로 묶는다(가공품 A01·B01) | 소요 작업이 크리티컬 상, 그 밖 중 |
| 6001004 Over-run 미조치 | 작업·Over-run 등록일 | 상 |
| 6001005 GR 블로커 | 이슈 번호 | 계획일 지남 상, 그 밖 중 |
| 6001006 예산 초과 | 예산과목 | 중 |

상태: 조건이 성립하면 `발생중`(처음이면 새 행, 이어지면 `last_date`·등급·내용·근거만 고침), 다음 집계에서 성립하지 않으면 `해소`(`resolved_date` = 그 기준일).
해소된 뒤 다시 생기면 새 행이다(알림도 다시). 사람이 닫는 길은 없다. `RP_EW_HIGH`: 등급이 상이고 `notified_at`이 비었고 규칙이 6001001이 아닌 경보에 한 번.
수신자는 그 프로젝트의 PM과 PMO. 판정은 종료한 프로젝트를 빼고 모든 대상 프로젝트에 한다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from .models import RpEarlyWarning

R_UNIT, R_NCR, R_MAT, R_OVERRUN, R_GATE, R_COST = "호기 납기 위험", "납기 임박 미결 NCR", "자재가 작업 시작을 막음", "Over-run 미조치", "GR 블로커", "예산 초과"
LEVEL_RANK = {"상": 0, "중": 1, "하": 2}
CAUSE_ORDER = {"NCR": 0, "조달": 1, "Over-run": 2, "작업 지연": 3}


def _cfg(s: Session, key: str, default: int) -> int:
    from ..sy.services import config

    return int(config(key, default, session=s))


def md(d: date | None) -> str:
    return d.strftime("%m-%d") if d else "—"


def cand(rule: str, level: str, ident: tuple, message: str, *, target_name: str, ref_kind: str, ref_key: str, unit_seq=None, task_key=None, task_seq=None,
         due_date=None, over_days=None, action_dept_seq=None, loose: tuple | None = None) -> dict[str, Any]:
    return {"rule": rule, "level": level, "ident": (rule, *ident), "loose": (rule, *(loose or ())) if loose else None, "message": message[:300],
            "target_name": target_name[:200], "ref_kind": ref_kind, "ref_key": str(ref_key)[:50], "unit_seq": unit_seq, "task_key": task_key, "task_seq": task_seq,
            "due_date": due_date, "over_days": over_days, "action_dept_seq": action_dept_seq}


def _join_names(names: list[str]) -> str:
    """같은 품명에 괄호 구분만 다른 줄들은 하나로 묶는다: `고압 헤더 가공품(HP 헤더 A)`, `고압 헤더 가공품(HP 헤더 B)` → `고압 헤더 가공품(HP 헤더 A·HP 헤더 B)`."""
    import re

    names = [n for n in dict.fromkeys(names) if n]
    parts = [re.fullmatch(r"(.*?)\((.*)\)", n) for n in names]
    if len(names) > 1 and all(parts) and len({m.group(1) for m in parts}) == 1:
        return f"{parts[0].group(1)}({'·'.join(m.group(2) for m in parts)})"
    return ", ".join(names)


def _dept_of_pm(s: Session, p: dict[str, Any], base: date) -> int | None:
    from ..sy.services import dept_of

    return dept_of(p["pm_user_seq"], base, session=s) if p.get("pm_user_seq") else None


def _unit_name(u: dict[str, Any]) -> str:
    return u.get("unit_name") or (f"{u['erp_unit_no']}호기" if u.get("erp_unit_no") else "호기")


def candidates(s: Session, p: dict[str, Any], base: date, raw: dict[str, Any]) -> list[dict[str, Any]]:
    from pms.modules.mf import services as mf

    from ..pj.models import WbTask

    pid = p["pjt_seq"]
    over_hi, left_hi = _cfg(s, "RP_EW_HIGH_OVER_DAYS", 14), _cfg(s, "RP_EW_HIGH_LEFT_DAYS", 30)
    ncr_days, gate_days, cu_days = _cfg(s, "RP_EW_NCR_DAYS", 30), _cfg(s, "RP_EW_GATE_DAYS", 14), _cfg(s, "RP_EW_CATCHUP_DAYS", 5)
    units = raw.get("units") or []
    todo = {u["unit_seq"]: u for u in units if u.get("ship_status") != "Y" and not u.get("deliv_date")}
    out: list[dict[str, Any]] = []
    ncrs = mf.list_ncr(s, pjt_seq=pid, status="open") or []
    ncr_no = {n.get("ncr_seq"): n.get("ncr_no") for n in ncrs}
    mats = mf.list_mat(s, pjt_seq=pid, alert="alert") or []
    mat_po = {m.get("mat_seq"): (m.get("last_po_no") or m.get("item_no")) for m in mats}

    # 6001001
    for u in todo.values():
        j = u.get("judge")
        if j not in ("지연", "위험", "주의"):
            continue
        fl, due, exp = u.get("float_days"), u.get("due_date"), u.get("fc_ship_date")
        left = (due - base).days if due else None
        if j == "주의":
            level = "하"
            msg = f"출하 예상 {md(exp)}, 납기 {md(due)}까지 여유 {fl if fl is not None else '—'}일(납기 판정 주의)"
        else:
            high = j == "지연" or (fl is not None and -fl >= over_hi) or (left is not None and left <= left_hi)
            level = "상" if high else "중"
            if fl is not None and fl < 0:
                msg = f"출하 예상 {md(exp)}, 납기 {md(due)}보다 {-fl}일 늦음"
            else:
                msg = f"출하 예상 {md(exp)}, 납기 {md(due)}(납기 판정 {j})"
        causes = sorted(u.get("causes") or [], key=lambda c: CAUSE_ORDER.get(c.get("kind"), 9))
        c0 = causes[0] if causes else None
        kind, key, dept = "NCR", "", None
        if c0:
            dept = c0.get("action_dept_seq")
            if c0["kind"] == "NCR":
                kind, key = "NCR", ncr_no.get(c0.get("ref_key")) or str(c0.get("ref_key"))
            elif c0["kind"] == "조달":
                kind, key = "MAT", mat_po.get(c0.get("ref_key")) or str(c0.get("ref_key"))
            elif c0["kind"] == "Over-run":
                kind, key = "OVERRUN", str(c0.get("ref_key"))
            else:
                kind, key = "ISSUE", str(c0.get("ref_key") or c0.get("task_key") or "")
        out.append(cand(R_UNIT, level, (u["unit_seq"],), msg, target_name=_unit_name(u), ref_kind=kind, ref_key=key, unit_seq=u["unit_seq"], due_date=due,
                        over_days=None if fl is None else -fl, action_dept_seq=dept))
    # 6001002
    for n in ncrs:
        u = todo.get(n.get("unit_seq"))
        if u is None or not u.get("due_date"):
            continue
        left = (u["due_date"] - base).days
        if left > ncr_days:
            continue
        txt = f"D-{left}" if left >= 0 else f"D+{-left}"
        out.append(cand(R_NCR, "상" if left <= 14 else "중", (n["ncr_no"],), f"납기 {txt}, 미결 NCR {n['ncr_no']}", target_name=_unit_name(u), ref_kind="NCR",
                        ref_key=n["ncr_no"], unit_seq=u["unit_seq"], task_key=n.get("task_key"), due_date=u["due_date"], action_dept_seq=n.get("action_dept_seq")))
    # 6001003: 같은 호기·소요 작업·근거(발주번호)의 자재 줄들은 한 원인이므로 경보 하나로 묶는다(고압 헤더 가공품 A01·B01은 같은 발주)
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for m in mats:
        if int(m.get("impact_days") or 0) <= 0:
            continue
        ref = m.get("last_po_no") or m.get("item_no") or ""
        groups.setdefault((m.get("unit_seq"), m.get("use_task_key"), ref), []).append(m)
    for (unit_seq, tk, ref), grp in groups.items():
        m = max(grp, key=lambda x: int(x.get("impact_days") or 0))  # 가장 늦게 들어오는 줄이 작업 시작을 정한다
        days = int(m.get("impact_days") or 0)
        t = s.scalars(select(WbTask).where(WbTask.task_key == tk)).first() if tk else None
        u = todo.get(unit_seq) or {}
        names = _join_names([x.get("item_name") or "" for x in grp])
        msg = f"{names} 납품예정 {md(m.get('cur_due_date'))}, 작업 계획시작 {md(m.get('use_plan_from'))} (제작 영향 {days}일)"
        out.append(cand(R_MAT, "상" if t is not None and t.is_critical else "중", (unit_seq, tk, ref), msg,
                        target_name=(t.task_name if t is not None and t.task_name else m.get("item_name") or ""), ref_kind="MAT", ref_key=ref, unit_seq=unit_seq,
                        task_key=tk, task_seq=t.task_seq if t is not None else None, due_date=u.get("due_date"), over_days=days,
                        action_dept_seq=m.get("action_dept_seq"), loose=(unit_seq, tk)))
    # 6001004
    from pms.modules.wk import services as wk  # noqa: F401  (처리 이름 표시용. 자료는 raw에서 온다)

    alert_days = _cfg(s, "wk.overrun_alert_days", 14)
    pm_dept = _dept_of_pm(s, p, base)
    for t in raw.get("delays") or []:
        o, cu = t.get("overrun"), t.get("catchup")
        if not o or not t.get("overrun_effective_yn") or cu is not None or not o.get("alerted_at") or int(o.get("days") or 0) < alert_days:
            continue
        m = (base - o["alerted_at"].date()).days
        if m < cu_days:
            continue
        reg = o["reg_at"].date().isoformat() if o.get("reg_at") else str(o.get("overrun_seq"))
        out.append(cand(R_OVERRUN, "상", (t["task_key"], reg), f"Over-run {o['days']}일, PM 알림 뒤 {m}일 동안 Catch-Up Plan 없음", target_name=_task_name(s, t),
                        ref_kind="OVERRUN", ref_key=reg, task_key=t["task_key"], task_seq=t.get("task_seq"), over_days=int(o["days"]), action_dept_seq=pm_dept))
    # 6001005
    from ..sy.services import dept_of

    for b in (raw.get("issues") or {}).get("gr_blockers") or []:
        plan = b.get("gate_plan_to")
        if plan is None or (plan - base).days > gate_days:
            continue
        from ..gr.models import IsIssue

        iss = s.get(IsIssue, b["issue_seq"])
        dept = iss.action_dept_seq if iss is not None else None
        if dept is None and iss is not None and iss.action_user_seq:
            dept = dept_of(iss.action_user_seq, base, session=s)
        out.append(cand(R_GATE, "상" if plan < base else "중", (b["issue_label"],), f"{b['gate_code']} 계획 {md(plan)}, 블로커 이슈 {b['issue_label']} 미해결",
                        target_name=b.get("gate_code") or "", ref_kind="ISSUE", ref_key=b["issue_label"], due_date=plan, action_dept_seq=dept))
    # 6001006
    for a in raw.get("accts") or []:
        if a.get("bal_state") == 2 and a.get("balance", 0) < 0:
            out.append(cand(R_COST, "중", (a["acct_name"],), f"예산과목 {a['acct_name']} 예산 초과 {-int(a['balance']):,}원", target_name=p.get("pjt_name") or "",
                            ref_kind="COST", ref_key=a["acct_name"], action_dept_seq=pm_dept))
    return out


def _task_name(s: Session, t: dict[str, Any]) -> str:
    from ..pj.models import WbTask

    row = s.get(WbTask, t["task_seq"]) if t.get("task_seq") else None
    return (row.task_name if row is not None and row.task_name else "") or ""


def apply(s: Session, *, p: dict[str, Any], base: date, raw: dict[str, Any]) -> dict[str, Any]:
    """프로젝트 하나의 경보를 판정해 `rp_early_warning`에 쓴다. 반환 `{new, resolved, notify: [새로 상이 된 행], max_level_cd, open_cnt}`."""
    pid = p["pjt_seq"]
    open_cd, done_cd = code("6003", "발생중", session=s), code("6003", "해소", session=s)
    cands = [] if p.get("status") == "종료" else candidates(s, p, base, raw)
    existing = list(s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.pjt_seq == pid, RpEarlyWarning.status_cd == open_cd).order_by(RpEarlyWarning.ew_seq)))
    rule_name = {cd: code_name(cd) for cd in {e.rule_cd for e in existing}}

    def ident_of(e: RpEarlyWarning) -> tuple:
        r = rule_name[e.rule_cd]
        return (r, e.unit_seq) if r == R_UNIT else (r, e.unit_seq, e.task_key, e.ref_key) if r == R_MAT else (r, e.task_key, e.ref_key) if r == R_OVERRUN else (r, e.ref_key)

    def key_of(c: dict[str, Any]) -> tuple:
        r = c["rule"]
        i = c["ident"][1:]
        if r == R_MAT:
            return (r, *i)
        if r == R_OVERRUN:
            return (r, *i)
        return (r, *i)

    matched: dict[int, dict[str, Any]] = {}
    left_c = []
    by_ident = {ident_of(e): e for e in existing}
    used: set[int] = set()
    for c in cands:
        e = by_ident.get(key_of(c))
        if e is not None and e.ew_seq not in used:
            matched[e.ew_seq] = c
            used.add(e.ew_seq)
        else:
            left_c.append(c)
    # 발주번호처럼 바뀔 수 있는 근거는 (규칙, 호기, 작업)이 같으면 같은 경보로 이어 간다
    rest = []
    for c in left_c:
        e = next((x for x in existing if x.ew_seq not in used and c.get("loose") and (rule_name[x.rule_cd], x.unit_seq, x.task_key) == c["loose"]), None)
        if e is None:
            rest.append(c)
        else:
            matched[e.ew_seq] = c
            used.add(e.ew_seq)
    notify, new_n, res_n = [], 0, 0
    level_cd = {n: code("6002", n, session=s) for n in LEVEL_RANK}
    for e in existing:
        c = matched.get(e.ew_seq)
        if c is None:
            e.status_cd, e.resolved_date = done_cd, base
            res_n += 1
            continue
        e.last_date, e.level_cd, e.message, e.ref_kind, e.ref_key = base, level_cd[c["level"]], c["message"], c["ref_kind"], c["ref_key"]
        e.target_name, e.due_date, e.over_days, e.action_dept_seq = c["target_name"], c["due_date"], c["over_days"], c["action_dept_seq"]
        e.task_seq = c["task_seq"] if c["task_seq"] is not None else e.task_seq
        if c["level"] == "상" and e.notified_at is None and rule_name[e.rule_cd] != R_UNIT:
            notify.append(e)
    for c in rest:
        e = RpEarlyWarning(pjt_seq=pid, unit_seq=c["unit_seq"], task_seq=c["task_seq"], task_key=c["task_key"], target_name=c["target_name"],
                           rule_cd=code("6001", c["rule"], session=s), level_cd=level_cd[c["level"]], message=c["message"], due_date=c["due_date"],
                           over_days=c["over_days"], ref_kind=c["ref_kind"], ref_key=c["ref_key"], action_dept_seq=c["action_dept_seq"], status_cd=open_cd,
                           first_date=base, last_date=base)
        s.add(e)
        s.flush()
        new_n += 1
        if c["level"] == "상" and c["rule"] != R_UNIT:
            notify.append(e)
    s.flush()
    live = list(s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.pjt_seq == pid, RpEarlyWarning.status_cd == open_cd)))
    best = min((LEVEL_RANK[code_name(e.level_cd)] for e in live), default=None)
    mx = None if best is None else level_cd[next(n for n, r in LEVEL_RANK.items() if r == best)]
    return {"new": new_n, "resolved": res_n, "notify": notify, "max_level_cd": mx, "open_cnt": len(live)}


def resolve_gone(s: Session, base: date, keep: set[int]) -> int:
    """이번 집계의 판정 대상이 아닌 프로젝트(종료 연도가 지난 것 등)의 발생중 경보를 해소한다."""
    open_cd, done_cd = code("6003", "발생중", session=s), code("6003", "해소", session=s)
    n = 0
    for e in s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.status_cd == open_cd)):
        if e.pjt_seq not in keep:
            e.status_cd, e.resolved_date = done_cd, base
            n += 1
    return n


def notify_high(s: Session, rows: list[RpEarlyWarning], base: date) -> int:
    """새로 상이 된 경보(6001001 제외)에 `RP_EW_HIGH`를 넣는다. 수신자 = PM·PMO, 중복 키 = `ew_seq`. 넣은 알림 수를 돌려준다."""
    from ..pj.models import PjProject
    from ..sy.notify import nt_put

    n = 0
    for e in rows:
        if e.notified_at is not None:
            continue
        p = s.get(PjProject, e.pjt_seq)
        if p is None:
            continue
        rcpt = [u for u in dict.fromkeys([p.pm_user_seq, p.pmo_user_seq]) if u]
        e.notified_at = clock.now()
        if not rcpt:
            continue
        made = nt_put("RP_EW_HIGH", rcpt, {"pjt_seq": e.pjt_seq, "ref_table": "rp_early_warning", "ref_seq": e.ew_seq, "task_key": e.task_key},
                      {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "target_name": e.target_name, "rule_name": code_name(e.rule_cd), "message": e.message,
                       "pjt_seq": e.pjt_seq, "ew_seq": e.ew_seq}, dedup_key=str(e.ew_seq), base_date=base, session=s)
        n += len(made)
    return n
