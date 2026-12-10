"""대시보드 자료 만들기 (PMS 06 5.1절 06-01·06-02·06-03, 7.2·7.3·7.12절). 화면 파일(`screens/s0601~s0603.py`)이 부르고, 응답 모양은 그 화면 파일 머리 주석의 표다.

- 06-01은 스냅샷(`rp_pjt_daily`·`rp_early_warning`)과 04·05의 집계 처리를 읽는다. 06-02·06-03은 실시간(S-Curve의 지난 실적선만 스냅샷)이다.
- 조회 범위: 모든 숫자는 01 `visible_projects`에 든 프로젝트만 센다(7.12절). 비용은 `CT_VIEW`가 있는 프로젝트만 보이고(구역 I, 경보 6001006) 나머지는 가린다.
- 다른 문서의 처리는 늦게 import해 `모듈.처리()`로 부른다(상대 독스트링이 정답). 값이 없으면 0·None·빈 목록이다.
- 읽기만 한다. 커밋하지 않는다.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from . import snapshot
from .models import RpEarlyWarning, RpPjtDaily

STATUS_ORDER = {"지연": 0, "진행중": 1, "시작전": 2, "홀드": 3, "종료": 4}
LEVEL_RANK = {"상": 0, "중": 1, "하": 2}
GR_CODES = [f"GR{i}" for i in range(1, 8)]


# ---------------------------------------------------------------- 공통 도우미


def cfg(s: Session, key: str, default):
    from ..sy.services import config

    return config(key, default, session=s)


def dept_name(s: Session, dept_seq: int | None, d: date | None = None) -> str | None:
    from ..sy.org import dept_name_at

    return dept_name_at(s, dept_seq, d) if dept_seq else None


def d_text(due: date | None, base: date) -> str | None:
    """납기 `D-72`(지났으면 `D+3`)."""
    if due is None:
        return None
    n = (due - base).days
    return f"D-{n}" if n >= 0 else f"D+{-n}"


def delta_text(n: int | None) -> str:
    """7.2절: `n건 증가`·`n건 감소`·`변동 없음`."""
    if not n:
        return "변동 없음"
    return f"{abs(n)}건 {'증가' if n > 0 else '감소'}"


def visible_set(s: Session, user_seq: int) -> set[int]:
    from ..sy.access import visible_projects

    return set(s.scalars(visible_projects(s, user_seq)))


def org_norm(v: str | None) -> str:
    return "당시 조직" if (v or "현재 조직").startswith("당시") else "현재 조직"


def in_scope(s: Session, row: RpPjtDaily, cond: dict[str, Any], cache: dict) -> bool:
    """사업부·부서(하위 포함, 책임부서 기준)·조직 기준 조건(5.0절). 부서 묶기는 01 `dept_rollup`이다.

    `당시 조직`은 스냅샷 행의 그날 책임부서를 그날 경로로, `현재 조직`은 그 부서를 후속 부서까지 따라가 지금 경로로 묶는다.
    """
    from ..sy.org import dept_rollup

    if cond.get("biz_unit_seq") and row.biz_unit_seq != int(cond["biz_unit_seq"]):
        return False
    if cond.get("dept_seq"):
        if row.dept_seq is None:
            return False
        basis = org_norm(cond.get("org_basis"))
        k = (row.dept_seq, basis, row.base_date if basis.startswith("당시") else None)
        if k not in cache:
            cache[k] = {n.dept_seq for n in dept_rollup(s, row.dept_seq, basis, row.base_date)}
        return int(cond["dept_seq"]) in cache[k]
    return True


def scoped_rows(s: Session, base: date, visible: set[int], cond: dict[str, Any], cache: dict | None = None) -> list[RpPjtDaily]:
    cache = cache if cache is not None else {}
    return [r for r in snapshot.snap_rows(s, base, visible) if in_scope(s, r, cond, cache)]


def status_name(r: RpPjtDaily) -> str:
    return code_name(r.status_cd)


def can_cost(s: Session, user_seq: int, pjt_seq: int, cache: dict) -> bool:
    from ..sy.access import can

    if pjt_seq not in cache:
        cache[pjt_seq] = can(s, user_seq, pjt_seq, "CT_VIEW")
    return cache[pjt_seq]


def month_first(ym: str) -> date:
    return date(int(ym[:4]), int(ym[4:]), 1)


def add_month(d: date, n: int) -> date:
    i = d.year * 12 + d.month - 1 + n
    return date(i // 12, i % 12 + 1, 1)


# ---------------------------------------------------------------- 경보 띠 (구역 A, 06-02 구역 H)


def warning_rows(s: Session, user_seq: int, base: date, pjt_ids: set[int], *, limit: int | None = None, with_resolved: bool = False,
                 names: dict[int, str] | None = None) -> tuple[list[dict[str, Any]], int]:
    """발생중 경보(+`with_resolved`면 최근 30일 해소)를 등급 → 납기 D-n 짧은 순 → 처음 생긴 날 순으로. `(줄, 전체 건수)`. 6001006은 `CT_VIEW`가 있는 프로젝트만."""
    from ..pj.models import PjProject

    open_cd = code("6003", "발생중", session=s)
    q = select(RpEarlyWarning).where(RpEarlyWarning.pjt_seq.in_(pjt_ids or {-1}))
    if with_resolved:
        q = q.where((RpEarlyWarning.status_cd == open_cd) | (RpEarlyWarning.resolved_date >= base - timedelta(days=30)))
    else:
        q = q.where(RpEarlyWarning.status_cd == open_cd)
    cost_rule = code("6001", "예산 초과", session=s)
    cache: dict = {}
    keep = [e for e in s.scalars(q) if e.rule_cd != cost_rule or can_cost(s, user_seq, e.pjt_seq, cache)]
    keep.sort(key=lambda e: (e.status_cd != open_cd, LEVEL_RANK[code_name(e.level_cd)], e.due_date is None, e.due_date or date.max, e.first_date, e.ew_seq))
    total = len(keep)
    shown = keep[:limit] if limit else keep
    pn = names if names is not None else {p.pjt_seq: p.pjt_name for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({e.pjt_seq for e in shown} or {-1})))}
    out = []
    for e in shown:
        end = e.resolved_date if e.status_cd != open_cd and e.resolved_date else base
        out.append({"ew_seq": e.ew_seq, "pjt_seq": e.pjt_seq, "pjt_name": pn.get(e.pjt_seq), "unit_seq": e.unit_seq, "target_name": e.target_name,
                    "level_cd": e.level_cd, "level": code_name(e.level_cd), "rule_cd": e.rule_cd, "rule": code_name(e.rule_cd), "message": e.message,
                    "due_date": e.due_date, "d_text": d_text(e.due_date, base), "ref_kind": e.ref_kind, "ref_key": e.ref_key,
                    "ref_text": e.ref_key, "action_dept_seq": e.action_dept_seq, "action_dept_name": dept_name(s, e.action_dept_seq, base),
                    "first_date": e.first_date, "days_text": f"{(end - e.first_date).days + 1}일째", "status": code_name(e.status_cd),
                    "resolved_date": e.resolved_date, "target_text": f"{pn.get(e.pjt_seq)} · {e.target_name}" if e.target_name and e.target_name != pn.get(e.pjt_seq)
                    else pn.get(e.pjt_seq)})
    return out, total


# ---------------------------------------------------------------- 06-01 종합 대시보드


def _compare_date(s: Session, base: date) -> date | None:
    """7.2절 비교 기준일: 최근 집계 기준일이 속한 달의 1일(1일이면 그 전 달 1일). 그 날 이후 가장 가까운 스냅샷을 쓴다(7.1절 6)."""
    first = base.replace(day=1)
    cmp = add_month(first, -1) if base.day == 1 else first
    return snapshot.nearest_snapshot_date(s, cmp, after=True)


def status_counts(rows: list[RpPjtDaily]) -> dict[str, int]:
    out = {"시작전": 0, "진행중": 0, "지연": 0, "종료": 0, "홀드": 0}
    for r in rows:
        out[status_name(r)] = out.get(status_name(r), 0) + 1
    return out


def status_cards(s: Session, base: date, rows: list[RpPjtDaily], visible: set[int], cond: dict[str, Any], cache: dict) -> dict[str, Any]:
    """구역 B 카드 4개와 증감(7.2절)."""
    cur = status_counts(rows)
    cmp_date = _compare_date(s, base)
    prev = None
    if cmp_date is not None and cmp_date != base:
        prev = status_counts(scoped_rows(s, cmp_date, visible, cond, cache))
    elif cmp_date == base:
        prev = dict(cur)  # 비교할 이른 스냅샷이 없으면 같은 날이라 변동 없음
    month_start = base.replace(day=1) if base.day != 1 else add_month(base, -1)
    closed_now = [r for r in rows if status_name(r) == "종료"]
    closed_month = sum(1 for r in closed_now if r.closed_date and r.closed_date >= month_start)
    d = {k: (None if prev is None else cur[k] - prev[k]) for k in ("진행중", "지연", "시작전")}
    return {"st_running": cur["진행중"], "st_running_delta": d["진행중"], "st_running_text": delta_text(d["진행중"]) if prev is not None else "비교 자료 없음",
            "st_delay": cur["지연"], "st_delay_delta": d["지연"], "st_delay_text": delta_text(d["지연"]) if prev is not None else "비교 자료 없음",
            "st_delay_urgent": sum(1 for r in rows if r.due_risk_unit_cnt > 0),
            "st_ready": cur["시작전"], "st_ready_delta": d["시작전"], "st_ready_text": delta_text(d["시작전"]) if prev is not None else "비교 자료 없음",
            "st_closed": len(closed_now), "st_closed_delta": closed_month, "st_closed_text": delta_text(closed_month),
            "compare_date": cmp_date}


def month_chart(s: Session, base: date, visible: set[int], cond: dict[str, Any], cache: dict) -> tuple[list[dict], list[dict]]:
    """구역 D(7.3절): 최근 12개월. 시작전·진행중·지연은 M+1월 1일 스냅샷(이번 달은 최근 집계일), 완료는 `closed_date`가 M인 프로젝트 수. `(상태별 줄, 유형별 줄)`."""
    from ..pj.models import PjType

    types = {t.type_seq: t.type_name for t in s.scalars(select(PjType))}
    first = base.replace(day=1)
    months = [add_month(first, -i) for i in range(11, -1, -1)]
    closed: dict[int, date] = {}
    lo = months[0]
    for r in s.scalars(select(RpPjtDaily).where(RpPjtDaily.closed_date >= lo, RpPjtDaily.closed_date <= base).order_by(RpPjtDaily.base_date)):
        if r.pjt_seq in visible and in_scope(s, r, cond, cache):
            closed[r.pjt_seq] = r.closed_date
    by_state, by_type = [], []
    for m in months:
        ym = m.strftime("%Y%m")
        at = base if m == first else snapshot.nearest_snapshot_date(s, add_month(m, 1), after=True)
        if at is None or at > base:
            at = None
        rows = scoped_rows(s, at, visible, cond, cache) if at else []
        c = status_counts(rows)
        run, dl = c["진행중"], c["지연"]
        by_state.append({"ym": ym, "ym_text": f"{ym[:4]}-{ym[4:]}", "snap_date": at, "wait": c["시작전"], "running": run, "delay": dl,
                         "done": sum(1 for d in closed.values() if d.strftime("%Y%m") == ym), "delay_pct": round(dl / (run + dl) * 100, 1) if (run + dl) else None})
        tc: dict[int | None, int] = {}
        for r in rows:
            if status_name(r) in ("시작전", "진행중", "지연"):
                tc[r.type_seq] = tc.get(r.type_seq, 0) + 1
        for t_seq, n in sorted(tc.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            by_type.append({"ym": ym, "ym_text": f"{ym[:4]}-{ym[4:]}", "type_seq": t_seq, "type_name": types.get(t_seq) or "유형 없음", "cnt": n})
    return by_state, by_type


def donut(s: Session, user_seq: int, day: date, visible: set[int], cond: dict[str, Any], cache: dict) -> dict[str, Any]:
    """구역 E: 기준일 스냅샷으로 도넛(범례 시작전·정상진행·지연진행·완료·홀드). 스냅샷이 없는 날은 그 날 이후 가장 가까운 스냅샷, 없으면 02 상태 이력으로 상태만 센다(6.4절)."""
    from ..pj import services as pj
    from ..pj.models import PjType

    at = snapshot.nearest_snapshot_date(s, day, after=True)
    types = {t.type_seq: t.type_name for t in s.scalars(select(PjType))}
    by: dict[str, int] = {}
    by_type: dict[tuple, dict] = {}
    note = None
    if at is not None:
        rows = scoped_rows(s, at, visible, cond, cache)
        for r in rows:
            n = status_name(r)
            by[n] = by.get(n, 0) + 1
            e = by_type.setdefault(r.type_seq, {"type_seq": r.type_seq, "type_name": types.get(r.type_seq) or "유형 없음", "wait": 0, "running": 0, "delay": 0,
                                                "done": 0, "hold": 0})
            e[{"시작전": "wait", "진행중": "running", "지연": "delay", "종료": "done", "홀드": "hold"}[n]] += 1
        if at != day:
            note = f"{day} 집계가 없어 {at} 집계로 보입니다"
    else:
        for p in pj.list_projects(s, base_date=day, user=user_seq) or []:
            by[p["status"]] = by.get(p["status"], 0) + 1
        at, note = day, "집계가 없는 날이라 프로젝트 상태만 보입니다(사업부·부서 조건은 적용하지 않음)"
    rows_out = [{"key": k, "label": lbl, "cnt": by.get(st, 0), "status": st} for k, lbl, st in (
        ("wait", "시작전", "시작전"), ("running", "정상진행", "진행중"), ("delay", "지연진행", "지연"), ("done", "완료", "종료"), ("hold", "홀드", "홀드"))]
    return {"snap_date": at, "total": sum(by.values()), "rows": rows_out, "by_type": list(by_type.values()), "note": note}


def gate_blocks(s: Session, base: date, pjt_ids: list[int], rows_by_pjt: dict[int, RpPjtDaily]) -> dict[str, Any]:
    """구역 C(GR 대기)·G·H를 04 `gate_summary` 하나로 채운다."""
    from pms.modules.gr import services as gr

    g = gr.gate_summary(s, as_of=base, pjt_seqs=pjt_ids) or {}
    counts = {c["name"]: c["count"] for c in g.get("status_counts") or []}
    mon = base - timedelta(days=base.weekday())
    week = [r for r in g.get("due_soon_or_delayed") or [] if r.get("plan_to") and mon <= r["plan_to"] <= mon + timedelta(days=6)]
    stat_rows = [{"name": c["name"], "count": c["count"]} for c in g.get("status_counts") or []]
    by_code: dict[str, dict[str, int]] = {c: {"normal": 0, "delay": 0} for c in GR_CODES}
    for cg in g.get("current_gates") or []:
        e = by_code.setdefault(cg["gate_code"], {"normal": 0, "delay": 0})
        r = rows_by_pjt.get(cg["pjt_seq"])
        e["delay" if r is not None and status_name(r) == "지연" else "normal"] += 1
    cc = g.get("check_counts") or {}
    return {"wait": counts.get("대기", 0) + counts.get("진행", 0), "week": len(week), "delay_cnt": g.get("delay_count", 0), "status_rows": stat_rows,
            "list": [{**r, "plan_to": r.get("plan_to")} for r in g.get("due_soon_or_delayed") or []],
            "gr_rows": [{"gate_code": k, "normal": v["normal"], "delay": v["delay"], "total": v["normal"] + v["delay"]} for k, v in by_code.items()],
            "check_rows": [{"key": k, "label": lbl, "cnt": cc.get(k, 0)} for k, lbl in (("pass", "Pass"), ("partial", "부분"), ("fail", "Fail"), ("none", "대기"))]}


def project_table(s: Session, user_seq: int, base: date, rows: list[RpPjtDaily], limit: int = 10) -> tuple[list[dict[str, Any]], int]:
    """구역 K: 10줄. 정렬 상태(지연 → 진행중 → 시작전 → 홀드 → 종료) → 납기일 이른 순. 위 % = 03 기준선 계획 진척률, 아래 % = 실적."""
    from pms.modules.mf import services as mf
    from pms.modules.pj import services as pj

    from ..pj.models import PjProject
    from . import services as rp

    heads = {p["pjt_seq"]: p for p in pj.list_projects(s, base_date=base) or []}
    ordered = sorted(rows, key=lambda r: (STATUS_ORDER.get(status_name(r), 9), r.next_due_date is None, r.next_due_date or date.max, r.pjt_seq))
    out = []
    for r in ordered[:limit]:
        h = heads.get(r.pjt_seq) or {}
        row = s.get(PjProject, r.pjt_seq)
        unit = next((u for u in mf.list_units(s, pjt_seq=r.pjt_seq) or [] if u["unit_seq"] == r.next_due_unit_seq), None) if r.next_due_unit_seq else None
        mh = rp.rs_pjt_mh(s, pjt_seq=r.pjt_seq, base_date=base) or {}
        plan_mh = (pj.plan_mh(s, pjt_seq=r.pjt_seq) or {}).get("total_mh")
        gate = f"{r.cur_gate_code} {code_name(r.gate_status_cd)}" if r.cur_gate_code and r.gate_status_cd else (r.cur_gate_code or None)
        out.append({
            "pjt_seq": r.pjt_seq, "pjt_name": h.get("pjt_name"), "pjt_no": h.get("erp_pjt_no"), "dept_seq": r.dept_seq, "dept_name": dept_name(s, r.dept_seq, base),
            "pm_name": h.get("pm_name"), "cust_name": h.get("cust_name"), "overseas": "해외" in (h.get("kind") or ""), "kind": h.get("kind"),
            "stage_name": h.get("current_stage"), "gr_text": gate, "plan_from": h.get("plan_from"), "plan_to": h.get("plan_to"),
            "due_date": r.next_due_date, "due_unit": unit["unit_name"] if unit else None,
            "due_text": f"{r.next_due_date}" + (f" ({unit['unit_name']})" if unit and unit.get("unit_name") else "") if r.next_due_date else None,
            "status": status_name(r), "plan_rate": None if r.progress_plan is None else float(r.progress_plan),
            "act_rate": None if r.progress_act is None else float(r.progress_act), "act_red": code_name(r.delay_judge_cd) == "지연" if r.delay_judge_cd else False,
            "module_text": f"{r.module_done}/{r.module_total}" if r.module_total else "—", "act_mh": float(r.act_mh), "mh_prov": bool(mh.get("has_provisional")),
            "plan_mh": plan_mh, "issue_cnt": r.issue_open, "ncr_cnt": r.ncr_open, "sec_grade": code_name(row.sec_grade_cd) if row else None})
    return out, len(rows)


def overview(s: Session, user_seq: int, cond: dict[str, Any]) -> dict[str, Any]:
    """06-01 전체 자료(`head` 칸들과 시트 id → 줄). 화면 파일이 모양을 맞춰 돌려준다."""
    from pms.modules.gr import services as gr
    from pms.modules.mf import services as mf

    from ..pj.models import PjType  # noqa: F401
    from ..sy.models import SyDept  # noqa: F401

    st = snapshot.run_state(s)
    base = st["base_date"]
    head: dict[str, Any] = {"has_snapshot": st["has_snapshot"], "base_date": base, "base_at": st["base_at"],
                            "base_text": (f"집계 기준 {st['base_at']:%Y-%m-%d %H:%M}" if st["base_at"] else "집계 기준 없음") if st["has_snapshot"] else "집계 기준 없음",
                            "failed_today": st["failed_today"], "stale_note": st["stale_note"],
                            "fail_text": "오늘 집계 실패" if st["failed_today"] else None}
    sheets: dict[str, list[dict[str, Any]]] = {k: [] for k in (
        "a_warn", "d_month", "d_month_type", "e_donut", "e_donut_type", "f_matrix", "f_risk", "g_gate", "g_list", "h_gr", "h_check", "i_otd", "j_dept_issue",
        "k_projects")}
    if base is None:
        return {"head": head, "sheets": sheets}
    visible = visible_set(s, user_seq)
    cache: dict = {}
    rows = scoped_rows(s, base, visible, cond, cache)
    ids = [r.pjt_seq for r in rows]
    by_pjt = {r.pjt_seq: r for r in rows}
    head.update(status_cards(s, base, rows, visible, cond, cache))
    # A
    limit = int(cfg(s, "RP_DASH_WARN_ROWS", 5))
    warn, total = warning_rows(s, user_seq, base, set(ids), limit=limit)
    sheets["a_warn"] = warn
    head.update(warn_total=total, warn_more=max(total - len(warn), 0), warn_empty_text=None if total else "발생중인 조기 경보가 없습니다")
    # C, G, H
    gb = gate_blocks(s, base, ids, by_pjt)
    isum = gr.issue_summary(s, pjt_seqs=ids, as_of=base) or {}
    first_m = base.replace(day=1)
    otd = mf.otd_rate(s, date_from=add_month(first_m, -11), date_to=base, base_date=base, pjt_seqs=ids, monthly=True) or {}
    rate, target = otd.get("rate"), otd.get("target_rate")
    head.update(gr_wait=gb["wait"], gr_week=gb["week"], gr_week_text=f"이번 주 예정 {gb['week']}건", issue_open=isum.get("open_count", 0),
                issue_urgent=isum.get("urgent_open_count", 0), issue_urgent_text=f"긴급 High {isum.get('urgent_open_count', 0)}건",
                otd_rate=rate, otd_target=target, otd_diff=None if rate is None or target is None else round(rate - target, 1),
                otd_text=None if rate is None or target is None else f"목표 {target:g}% 대비 {rate - target:+.1f}%p", gate_delay=gb["delay_cnt"])
    # D, E
    sheets["d_month"], sheets["d_month_type"] = month_chart(s, base, visible, cond, cache)
    dday = cond.get("donut_date") or base
    if isinstance(dday, str):
        dday = date.fromisoformat(dday[:10])
    dn = donut(s, user_seq, dday, visible, cond, cache)
    sheets["e_donut"], sheets["e_donut_type"] = dn["rows"], dn["by_type"]
    head.update(donut_date=dn["snap_date"], donut_total=dn["total"], donut_note=dn["note"])
    # F
    rk = gr.risk_summary(s, pjt_seqs=ids) or {}
    sheets["f_matrix"] = [{"prob": c["prob"], "impact": c["impact"], "count": c["count"]} for c in rk.get("matrix") or []]
    sheets["f_risk"] = list((rk.get("attention_list") or [])[:5])
    head.update(risk_attn=rk.get("attention_count", 0), risk_managing=rk.get("managing_count", 0), risk_to_issue=rk.get("to_issue_count", 0))
    # G, H
    sheets["g_gate"], sheets["g_list"] = gb["status_rows"], gb["list"]
    sheets["h_gr"], sheets["h_check"] = gb["gr_rows"], gb["check_rows"]
    # I
    sheets["i_otd"] = [{"ym": m["ym"], "ym_text": f"{m['ym'][:4]}-{m['ym'][4:]}", "rate": m.get("rate"), "target": target, "target_cnt": m.get("target_cnt", 0),
                        "ok_cnt": m.get("ok_cnt", 0)} for m in otd.get("months") or []]
    # J
    sheets["j_dept_issue"] = [{"dept_seq": d["dept_seq"], "dept_name": dept_name(s, d["dept_seq"], base) or "부서 없음", "urgent": d["urgent_count"],
                               "other": d["open_count"] - d["urgent_count"], "total": d["open_count"]} for d in isum.get("open_by_action_dept") or []]
    # K
    sheets["k_projects"], k_total = project_table(s, user_seq, base, rows)
    head["k_total"] = k_total
    return {"head": head, "sheets": sheets}


# ---------------------------------------------------------------- 06-02 프로젝트 대시보드 (실시간)


def project_dashboard(s: Session, user_seq: int, pjt_seq: int, cond: dict[str, Any]) -> dict[str, Any]:
    """06-02 구역 A~I(J 신호등은 2차). 부르는 화면이 `require_project(PJ_VIEW)`를 먼저 한다."""
    from pms.modules.gr import services as gr
    from pms.modules.mf import services as mf
    from pms.modules.pj import services as pj
    from pms.modules.wk import services as wk

    from ..pj.models import PjProject
    from ..sy.access import can
    from . import assign, scurve
    from . import services as rp

    today = clock.today()
    p = next((x for x in pj.list_projects(s) or [] if x["pjt_seq"] == pjt_seq), None) or {}
    row = s.get(PjProject, pjt_seq)
    dl = wk.wk_project_delay_get(s, pjt_seq=pjt_seq) or {}
    mh = rp.rs_pjt_mh(s, pjt_seq=pjt_seq) or {}
    sc = scurve.s_curve(s, pjt_seq=pjt_seq, baseline=cond.get("baseline") or None, today=today)
    st = snapshot.run_state(s)
    head = {"pjt_seq": pjt_seq, "pjt_name": p.get("pjt_name"), "pjt_no": p.get("erp_pjt_no"), "cust_name": p.get("cust_name"), "pm_name": p.get("pm_name"),
            "pmo_name": p.get("pmo_name"), "status": p.get("status"), "plan_from": p.get("plan_from"), "plan_to": p.get("plan_to"),
            "plan_rate": dl.get("base_plan_rate"), "act_rate": dl.get("rate"), "act_red": dl.get("judge") == "지연", "stage_name": p.get("current_stage"),
            "act_mh": mh.get("mh_total"), "mh_prov": bool(mh.get("has_provisional")), "sec_grade": code_name(row.sec_grade_cd) if row else None,
            "base_text": f"집계 기준 {st['base_at']:%Y-%m-%d %H:%M}" if st.get("base_at") else None, "today": today,
            "baseline": sc["baseline"], "scurve_text": sc["text"], "plan_now": sc["plan_rate"], "act_now": sc["actual_rate"], "gap_pp": sc["gap_pp"],
            "gap_days": sc["gap_days"], "forecast_end": sc["forecast_end"], "cost_visible": False}
    sheets: dict[str, list[dict[str, Any]]] = {}
    sc_cards = pj.stage_cards(s, pjt_seq=pjt_seq) or {}
    sheets["a_stage"] = list(sc_cards.get("cards") or [])
    kt = pj.key_task_table(s, pjt_seq=pjt_seq) or {}
    head.update(key_stage_name=kt.get("stage_name"), current_stage_task_seq=sc_cards.get("current_stage_task_seq"))
    sheets["b_key"] = list(kt.get("rows") or [])
    tc = wk.wk_task_counts(s, pjt_seq=pjt_seq) or {}
    sheets["c_task"] = [{"key": k, "label": lbl, "status": lbl, "cnt": tc.get(f, 0)} for k, lbl, f in (
        ("wait", "시작전", "todo_cnt"), ("running", "진행중", "doing_cnt"), ("delay", "지연", "delay_cnt"), ("done", "완료", "done_cnt"))]
    head["task_total"] = tc.get("leaf_total", 0)
    isum = gr.issue_summary(s, pjt_seq=pjt_seq) or {}
    sheets["d_issue_status"] = [{"code_cd": x["code_cd"], "label": x["name"], "cnt": x["count"]} for x in isum.get("by_status") or []]
    sheets["d_issue_type"] = [{"code_cd": x["code_cd"], "label": x["name"], "cnt": x["count"]} for x in isum.get("by_type") or []]
    lo = today.replace(day=1)
    hi = add_month(lo, 2) - timedelta(days=1)  # 이번 달과 다음 달만
    tree = assign.assignment_tree(s, viewer_user_seq=user_seq, pjt_seqs=[pjt_seq], only_open=True, date_from=lo, date_to=hi, with_unassigned=False)
    sheets["e_assign"] = list(tree.get("rows") or [])
    head.update(assign_from=lo, assign_to=hi)
    sheets["f_points"] = [{"date": x["date"], "plan": x["plan"], "actual": x["actual"], "forecast": x["forecast"]} for x in sc["points"]]
    sheets["f_baselines"] = [{**b, "selected": b["bl_no"] == sc["baseline"]} for b in sc["baselines"]]
    sheets["f_markers"] = list(sc["markers"])
    # G 호기별 납기
    due = mf.unit_due_status(s, pjt_seqs=[pjt_seq]) or {}
    ncr = (mf.open_ncr_count(s, pjt_seq=pjt_seq, group_by="unit") or {}).get("counts") or {}
    g = []
    for u in due.get("units") or []:
        shipped = u.get("ship_status") == "Y" or bool(u.get("deliv_date"))
        g.append({"unit_seq": u["unit_seq"], "unit_name": u.get("unit_name") or u.get("erp_unit_no"), "due_date": u.get("due_date"),
                  "exp_ship_date": None if shipped else u.get("fc_ship_date"), "float_days": None if shipped else u.get("float_days"), "judge": u.get("judge"),
                  "d_text": None if shipped else d_text(u.get("due_date"), today), "deliv_date": u.get("deliv_date"), "ncr_cnt": ncr.get(u["unit_seq"], 0)})
    sheets["g_unit"] = g
    # H 조기 경보(발생중 + 최근 30일 해소)
    sheets["h_warn"], head["warn_total"] = warning_rows(s, user_seq, today, {pjt_seq}, with_resolved=True)
    # I 비용 요약
    sheets["i_cost"] = []
    if can(s, user_seq, pjt_seq, "CT_VIEW"):
        cs = rp.ct_pjt_summary(s, pjt_seq=pjt_seq, viewer_user_seq=user_seq)
        if not cs.get("forbidden"):
            head["cost_visible"] = True
            sheets["i_cost"] = [{"budget_total": cs["budget_total"], "appro_cum": cs["appro_cum"], "cost_cum": cs["cost_cum"], "appro_rate": cs["appro_rate"],
                                 "cost_rate": cs["cost_rate"], "balance": cs["balance"], "low_bal_cnt": cs["low_bal_cnt"], "over_budget_cnt": cs["over_budget_cnt"],
                                 "last_confirmed_ym": cs["last_confirmed_ym"], "has_provisional": cs["has_provisional"]}]
    return {"head": head, "sheets": sheets}


# ---------------------------------------------------------------- 06-03 개인 대시보드 (실시간)


def personal(s: Session, user_seq: int) -> dict[str, Any]:
    """06-03: 로그인 사용자 기준. 카드 6, 작업·이슈 도넛, 예정작업(금주/차주), 내 지연 작업."""
    from pms.modules.gr import services as gr
    from pms.modules.wk import services as wk

    from ..gr.models import GrGate, IsIssue
    from ..pj.models import PjProject, PjTeam, WbTask, WbTaskAssign
    from ..sy.access import can
    from ..wk.models import WkActualReq, WkTaskState

    today = clock.today()
    vis = visible_set(s, user_seq)
    pjts = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(vis or {-1})))}
    prog_c, hold_c, done_c = code("2002", "진행", session=s), code("2002", "홀드", session=s), code("2002", "종료", session=s)
    tc = wk.wk_task_counts(s, user_seq=user_seq) or {}
    # 이슈(내가 조치자인 미결)
    closed = {code("4011", "종료", session=s), code("4011", "취소", session=s)}
    my_issues = [i for i in s.scalars(select(IsIssue).where(IsIssue.action_user_seq == user_seq, IsIssue.pjt_seq.in_(vis or {-1}))) if True]
    open_issues = [i for i in my_issues if i.status_cd not in closed]
    # 승인요청(내가 승인자인 진행중 실적 요청)
    doing = code("3030", "진행중", session=s)
    reqs = list(s.scalars(select(WkActualReq).where(WkActualReq.approver_seq == user_seq, WkActualReq.req_status_cd == doing, WkActualReq.pjt_seq.in_(vis or {-1}))))
    # 게이트리뷰 승인요청(심사중 게이트의 승인자 = 지정 승인자, 없으면 프로젝트 PMO)
    gates = [g for g in s.scalars(select(GrGate).where(GrGate.in_review == True, GrGate.is_void == False, GrGate.pjt_seq.in_(vis or {-1})))  # noqa: E712
             if (g.approver_user_seq or (pjts.get(g.pjt_seq).pmo_user_seq if pjts.get(g.pjt_seq) else None)) == user_seq]
    # 내 말단 작업
    mine = list(s.execute(select(WbTask, WkTaskState).join(WbTaskAssign, WbTaskAssign.task_seq == WbTask.task_seq)
                          .outerjoin(WkTaskState, WkTaskState.task_seq == WbTask.task_seq)
                          .where(WbTaskAssign.user_seq == user_seq, WbTask.pjt_seq.in_(vis or {-1}))).all())
    mine = [(t, st) for t, st in mine if st is not None and st.leaf_total is None]
    live = [(t, st) for t, st in mine if pjts.get(t.pjt_seq) and pjts[t.pjt_seq].mgmt_status_cd == prog_c and st.status_cd != code("3010", "완료", session=s)]
    dv = gr.deliv_required_check(s, task_seqs=[t.task_seq for t, _ in live]) or {}
    no_deliv = [t for t, _ in live if (dv.get(t.task_seq) or {}).get("is_required") and not (dv.get(t.task_seq) or {}).get("registered")]
    teams = [t for t in s.scalars(select(PjTeam).where(PjTeam.user_seq == user_seq, PjTeam.is_active == True))  # noqa: E712
             if t.pjt_seq in vis and pjts.get(t.pjt_seq) and pjts[t.pjt_seq].mgmt_status_cd != done_c]
    head = {"user_seq": user_seq, "today": today, "my_task": tc.get("doing_cnt", 0) + tc.get("delay_cnt", 0), "my_issue": len(open_issues), "my_req": len(reqs),
            "my_gate": len(gates), "my_deliv": len(no_deliv), "my_project": len({t.pjt_seq for t in teams})}
    sheets: dict[str, list[dict[str, Any]]] = {}
    sheets["task_donut"] = [{"key": k, "label": lbl, "cnt": tc.get(f, 0)} for k, lbl, f in (
        ("wait", "시작전", "todo_cnt"), ("running", "진행중", "doing_cnt"), ("delay", "지연", "delay_cnt"), ("done", "완료", "done_cnt"))]
    names_s = {c: code_name(c) for c in {i.status_cd for i in my_issues} | {i.type_cd for i in my_issues}}
    for sheet, attr in (("issue_status", "status_cd"), ("issue_type", "type_cd")):
        cnt: dict[str, int] = {}
        for i in my_issues:
            cnt[getattr(i, attr)] = cnt.get(getattr(i, attr), 0) + 1
        sheets[sheet] = [{"code_cd": c, "label": names_s[c], "cnt": n} for c, n in sorted(cnt.items())]
    # 예정작업 금주/차주(03 `wk_plan_targets`와 같은 조건: 계획 시작 또는 완료가 그 주에 있는 미완료 말단, 게이트 작업 제외)
    mon = today - timedelta(days=today.weekday())
    weeks = {"this": (mon, mon + timedelta(days=6)), "next": (mon + timedelta(days=7), mon + timedelta(days=13))}
    plan_rows = []
    for t, st in live:
        if st.is_gate:
            continue
        for wk_key, (a, b) in weeks.items():
            if any(x and a <= x <= b for x in (t.plan_from, t.plan_to)):
                from ..wk.common import approver_of, title_of, user_names

                pr = pjts[t.pjt_seq]
                appr = approver_of(s, t, pr)
                plan_rows.append({"week": wk_key, "pjt_seq": t.pjt_seq, "pjt_name": pr.pjt_name, "task_seq": t.task_seq, "task_key": t.task_key, "task_name": title_of(s, t),
                                  "approver_name": user_names(s, [appr]).get(appr), "plan_from": t.plan_from, "plan_to": t.plan_to, "rate": int(t.done_rate or 0)})
    sheets["plan_tasks"] = sorted(plan_rows, key=lambda r: (r["week"] != "this", r["plan_to"] or date.max, r["task_seq"]))
    # 내 지연 작업
    delay = []
    for d in wk.wk_delay_tasks(s, user_seq=user_seq) or []:
        if d.get("status") != "지연" or d.get("pjt_seq") not in vis:
            continue
        t = s.get(WbTask, d["task_seq"])
        pr = pjts.get(d["pjt_seq"])
        from ..wk.common import title_of

        delay.append({"pjt_seq": d["pjt_seq"], "pjt_name": pr.pjt_name if pr else None, "task_seq": d["task_seq"], "task_key": d["task_key"],
                      "task_name": title_of(s, t) if t else None, "plan_to": t.plan_to if t else None, "delay_type": d.get("delay_type"),
                      "delay_days": d.get("delay_days"), "has_overrun": d.get("overrun") is not None,
                      "overrun_text": f"+{d['overrun']['days']}일" if d.get("overrun") else None,
                      "can_overrun": d.get("overrun") is None and not d.get("is_gate") and can(s, user_seq, d["pjt_seq"], "WK_OVERRUN")})
    sheets["my_delay"] = delay
    return {"head": head, "sheets": sheets}
