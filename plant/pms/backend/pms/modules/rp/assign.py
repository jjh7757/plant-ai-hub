"""배정현황 (PMS 06 7.8절, 5.3절 06-08·06-10) — 사람 × 작업 × 기간 자료와 사용자의 배정 자료. 실시간으로 읽는다(저장하지 않는다).

원천: 02 `list_assignments`(작업 × 사람 × 단위%)와 `wb_task`(실적시작·예상완료·완료율·상태는 직접 읽는다), 이 모듈의 `rs_labor`(실적공수).
`assignment_tree`가 만드는 트리는 `부서 > 사람 > 작업`이고 줄 하나가 `rows`의 원소 하나다(깊이 우선 순서).

| 칸 | 뜻 |
|---|---|
| `row_id`·`parent_id`·`level` | 줄 식별자(`D:부서`, `U:부서:사람`, `T:부서:사람:작업`…), 상위 줄, 깊이(0 부서·묶음, 1 사람, 2 작업·`배정 밖 공수`) |
| `kind` | `dept`·`person`·`task`·`outside`(배정 밖 공수)·`unassigned`(미배정 묶음)·`unassigned_task`·`unreg`(미등록 사번 묶음)·`unreg_emp` |
| `name` | 작업명 열: 부서 `이름 (n명)`, 사람 `이름 · 직급`, 작업 `4.5.3 작업명`(06-10은 `[프로젝트명] 작업명`) |
| `badge` | 사람 행의 재직구분 배지(`휴직`·`퇴직`), 그 밖은 None |
| `plan_days`·`plan_from`·`plan_to` | 작업 행: 계획 기간(일)·계획시작·계획완료. 사람 행: `plan_from` = 가장 이른 계획시작 |
| `done_rate`·`unit_pct`·`status` | 작업 행: 완료율(승인된 값)·그 사람의 자원배정 단위(%)·작업 상태 이름(03) |
| `mh`·`mh_prov` | 실적공수(MH, 기간 안)·잠정이 섞였는가(`잠정`). 부서 행은 합, 사람 행은 그 사람의 이 범위 공수 전부(배정 밖 포함) |
| `task_cnt`·`delay_cnt` | 사람·부서 행: 완료 전 작업 수 / 그중 지연(상태 `지연`) |
| `bar` | 작업 행의 막대: `{from, to(계획), act_from(실적시작), fc_to(예상완료), done_rate, status, is_critical}`. 화면 앱이 완료율만큼 채우고 `act_from`이 계획보다 이르면 앞에 점선, `fc_to`가 계획완료보다 늦으면 뒤에 빗금을 그린다 |
| `overlaps`·`mh_days`·`bars` | 사람 행: 완료 전 작업이 둘 이상 겹치는 날짜 구간 `[[from, to]]`(진하게 칠한다), 실적공수가 있는 날 `[날짜]`(작은 점), 맡은 완료 전 작업의 계획 구간 `[[from, to]]` |
| `pjt_seq`·`pjt_no`·`pjt_name`·`task_seq`·`task_key`·`user_seq`·`dept_seq` | 키와 연결(작업 행을 누르면 02-07 작업 상세 창) |

사람의 부서: `현재 조직`이면 01 `sy_user`의 지금 부서, `당시 조직`이면 기간 시작일의 부서(01 `dept_of`. 그 날 이력이 없으면 지금 부서)다(5.3절).
실적공수의 분류(7.8절, 5.3절): 사람이 PMS에서 찾아진 공수 가운데 그 사람이 배정된 작업의 것은 그 작업 행에 붙고, 배정되지 않은 작업이거나 작업 키가 없는
공수는 그 사람 아래 `배정 밖 공수` 한 줄로 모은다. 사번을 PMS에서 못 찾은 공수는 맨 아래 `미등록 사번` 묶음이다(사람이 없으니 부서·이름 조건이 걸리면 뺀다).
그래서 조건이 없으면 부서 행의 `mh` 합과 `미등록 사번` 묶음의 합이 기간 안 `rs_labor` 합(취소 제외)과 같다.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name

from .models import RsLabor

OUTSIDE_LABEL = "배정 밖 공수"
UNREG_LABEL = "미등록 사번"
UNASSIGNED_LABEL = "미배정"


def default_period(today: date | None = None) -> tuple[date, date]:
    """기간 조건의 기본값: 이번 달 1일 ~ 말일."""
    d = today or clock.today()
    return d.replace(day=1), d.replace(day=calendar.monthrange(d.year, d.month)[1])


def norm_basis(basis: str | None) -> str:
    """`당시 조직`·`현재 조직`·`당시`·`현재` → `당시`·`현재`(기본 현재)."""
    from plant_common.errors import Invalid

    b = (basis or "현재").replace("조직", "").strip() or "현재"
    if b not in ("당시", "현재"):
        raise Invalid(f"조직 기준은 당시 조직·현재 조직 중 하나여야 합니다: {basis}")
    return b


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def overlap_ranges(ranges: list[tuple[date, date]], lo: date, hi: date) -> list[list[str]]:
    """구간들이 둘 이상 겹치는 날짜 구간(`lo`~`hi` 안, 이어지는 날은 한 구간으로)."""
    cnt: dict[date, int] = defaultdict(int)
    for a, b in ranges:
        d, end = max(a, lo), min(b, hi)
        while d <= end:
            cnt[d] += 1
            d += timedelta(days=1)
    out: list[list[date]] = []
    for d in sorted(k for k, v in cnt.items() if v >= 2):
        if out and out[-1][1] + timedelta(days=1) == d:
            out[-1][1] = d
        else:
            out.append([d, d])
    return [[a.isoformat(), b.isoformat()] for a, b in out]


def assignment_tree(s: Session, *, viewer_user_seq: int, pjt_seqs: list[int] | None = None, dept_seq: int | None = None,
                    org_basis: str = "현재", name: str | None = None, unit_seq: int | None = None, only_open: bool = True,
                    date_from: date | None = None, date_to: date | None = None, with_project: bool = False,
                    with_unassigned: bool = False) -> dict[str, Any]:
    """`부서 > 사람 > 작업` 줄 목록. 입력 프로젝트(`pjt_seqs`, 비우면 전부)는 조회자가 볼 수 있는 것만 남긴다(01 `visible_projects`).

    `dept_seq`(부서와 하위, 조직 기준으로 사람을 고름)·`name`(이름 일부)·`unit_seq`(그 호기의 작업과 공수만)·`only_open`(완료가 아닌 작업만)·
    `date_from`~`date_to`(작업 계획 기간이 겹치는 것과 실적공수 기간. 기본 이번 달)·`with_project`(06-10: 작업명 앞에 프로젝트명)·
    `with_unassigned`(06-08: 맨 아래 `미배정` 묶음. 부서·이름 조건이 있으면 뺀다).
    출력 `{"rows": [...], "date_from", "date_to", "org_basis", "person_cnt", "mh_total", "has_provisional", "pjt_seqs"}`.
    """
    from ..pj import services as pj
    from ..pj.models import PjProject, WbTask, WbTaskAssign
    from ..sy.access import visible_projects
    from ..sy.models import SyDept, SyUser
    from ..sy.org import dept_name_at, users_in_dept
    from ..sy.services import dept_of

    basis = norm_basis(org_basis)
    lo, hi = (date_from, date_to) if date_from and date_to else default_period()
    visible = set(s.scalars(visible_projects(s, viewer_user_seq)))
    scope = [p for p in (pjt_seqs or sorted(visible)) if p in visible]
    result: dict[str, Any] = {"rows": [], "date_from": lo, "date_to": hi, "org_basis": basis, "person_cnt": 0, "mh_total": 0.0,
                              "has_provisional": False, "pjt_seqs": scope}
    if not scope:
        return result
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(scope)))}

    # ---- 작업 × 사람 (02 `list_assignments`), 작업 쪽 값은 `wb_task`에서 직접
    assigns: list[dict[str, Any]] = []
    for pjt in scope:
        assigns += pj.list_assignments(s, pjt_seq=pjt, date_from=lo, date_to=hi)
    task_rows = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({a["task_seq"] for a in assigns} or {-1})))}

    def info(t: WbTask) -> dict[str, Any]:
        st = code_name(t.status_cd, session=s) if t.status_cd else None
        done = st == "완료" or (t.done_rate is not None and t.done_rate >= 100)
        return {"status": st or ("완료" if done else "시작전"), "done": done, "done_rate": float(t.done_rate) if t.done_rate is not None else 0.0}

    # 이 범위의 모든 배정(기간·필터와 상관없이): 어느 공수가 `배정 밖`인지 가리는 기준
    assigned_all = set(s.execute(select(WbTaskAssign.user_seq, WbTaskAssign.task_seq).join(WbTask, WbTask.task_seq == WbTaskAssign.task_seq)
                                 .where(WbTask.pjt_seq.in_(scope))).all())

    # ---- 실적공수(`rs_labor`): 사람별·작업별
    lq = select(RsLabor).where(RsLabor.pjt_seq.in_(scope), RsLabor.work_date >= lo, RsLabor.work_date <= hi, RsLabor.mh > 0)
    if unit_seq is not None:
        lq = lq.where(RsLabor.unit_seq == unit_seq)
    by_task: dict[tuple[int, int], list[Any]] = {}  # (사람, 작업) → [mh, 잠정]
    outside: dict[int, list[Any]] = {}
    total: dict[int, list[Any]] = {}
    days: dict[int, set[date]] = defaultdict(set)
    unreg: dict[str, list[Any]] = {}
    for r in s.scalars(lq):
        mh, prov = float(r.mh), not r.is_confirmed
        if r.user_seq is None:
            g = unreg.setdefault(r.emp_no, [0.0, False])
            g[0] += mh
            g[1] = g[1] or prov
            continue
        g = total.setdefault(r.user_seq, [0.0, False])
        g[0] += mh
        g[1] = g[1] or prov
        days[r.user_seq].add(r.work_date)
        if r.task_seq is not None and (r.user_seq, r.task_seq) in assigned_all:
            g = by_task.setdefault((r.user_seq, r.task_seq), [0.0, False])
        else:
            g = outside.setdefault(r.user_seq, [0.0, False])
        g[0] += mh
        g[1] = g[1] or prov

    # ---- 사람마다 보일 작업
    tasks_of: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for a in assigns:
        t = task_rows.get(a["task_seq"])
        if t is None or (unit_seq is not None and t.unit_seq != unit_seq):
            continue
        i = info(t)
        if only_open and i["done"]:
            continue
        tasks_of[a["user_seq"]].append({"a": a, "t": t, "i": i})
    persons = set(tasks_of) | set(total)
    users = {u.user_seq: u for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(persons or {-1})))}
    persons &= set(users)
    if name:
        persons = {u for u in persons if name.strip().lower() in (users[u].user_name or "").lower()}
    if dept_seq is not None:
        member = set(users_in_dept(s, dept_seq, include_sub=True, d=lo if basis == "당시" else None))
        persons &= member

    def dept_of_person(u: int) -> int | None:
        if basis == "당시":
            return dept_of(u, lo, session=s) or users[u].dept_seq
        return users[u].dept_seq

    by_dept: dict[int | None, list[int]] = defaultdict(list)
    for u in persons:
        by_dept[dept_of_person(u)].append(u)
    dept_meta = {d.dept_seq: d for d in s.scalars(select(SyDept).where(SyDept.dept_seq.in_({k for k in by_dept if k is not None} or {-1})))}

    def dept_label(d: int | None) -> str:
        if d is None:
            return "부서 미확인"
        return (dept_name_at(s, d, lo) if basis == "당시" else None) or (dept_meta[d].dept_name if d in dept_meta else str(d))

    order = sorted(by_dept, key=lambda d: (d is None, dept_meta[d].sort_no if d in dept_meta else 0, dept_label(d)))
    rows: list[dict[str, Any]] = []
    mh_sum, prov_any = 0.0, False
    for d in order:
        members = sorted(by_dept[d], key=lambda u: (users[u].user_name or "", u))
        dept_row = {"row_id": f"D:{d}", "parent_id": None, "level": 0, "kind": "dept", "name": f"{dept_label(d)} ({len(members)}명)", "dept_seq": d,
                    "mh": 0.0, "mh_prov": False, "task_cnt": 0, "delay_cnt": 0}
        rows.append(dept_row)
        for u in members:
            usr = users[u]
            items = sorted(tasks_of.get(u, []), key=lambda x: (x["t"].plan_from or date.max, x["t"].disp_id or 0, x["t"].task_seq))
            open_items = [x for x in items if not x["i"]["done"]]
            delay = sum(1 for x in open_items if x["i"]["status"] == "지연")
            tm = total.get(u, [0.0, False])
            status_name = code_name(usr.emp_status_cd, session=s)
            ranges = [(x["t"].plan_from, x["t"].plan_to or x["t"].plan_from) for x in open_items if x["t"].plan_from]
            person = {"row_id": f"U:{d}:{u}", "parent_id": dept_row["row_id"], "level": 1, "kind": "person",
                      "name": f"{usr.user_name} · {code_name(usr.grade_cd, session=s)}" if usr.grade_cd else usr.user_name,
                      "badge": status_name if status_name and status_name != "재직" else None, "user_seq": u, "dept_seq": d,
                      "plan_from": min((x["t"].plan_from for x in items if x["t"].plan_from), default=None), "mh": round(tm[0], 2), "mh_prov": tm[1],
                      "task_cnt": len(open_items), "delay_cnt": delay, "load_rate": None,
                      "overlaps": overlap_ranges([(a, b) for a, b in ranges], lo, hi) if len(ranges) > 1 else [],
                      "mh_days": sorted(_iso(x) for x in days.get(u, ())), "bars": [[_iso(a), _iso(b)] for a, b in ranges]}
            rows.append(person)
            for x in items:
                t, a, i = x["t"], x["a"], x["i"]
                lab = by_task.get((u, t.task_seq))
                label = f"{t.wbs_no or t.disp_id} {t.task_name}" if not with_project else f"[{projects[t.pjt_seq].pjt_name}] {t.task_name}"
                rows.append({"row_id": f"T:{d}:{u}:{t.task_seq}", "parent_id": person["row_id"], "level": 2, "kind": "task", "name": label,
                             "task_seq": t.task_seq, "task_key": t.task_key, "disp_id": t.disp_id, "wbs_no": t.wbs_no, "pjt_seq": t.pjt_seq,
                             "pjt_no": projects[t.pjt_seq].erp_pjt_no, "pjt_name": projects[t.pjt_seq].pjt_name, "user_seq": u, "dept_seq": d,
                             "unit_seq": t.unit_seq, "plan_days": t.plan_days, "plan_from": t.plan_from, "plan_to": t.plan_to,
                             "done_rate": i["done_rate"], "unit_pct": a["unit_pct"], "status": i["status"], "act_from": t.act_from, "fc_to": t.fc_to,
                             "mh": round(lab[0], 2) if lab else 0.0, "mh_prov": bool(lab and lab[1]),
                             "bar": {"from": _iso(t.plan_from), "to": _iso(t.plan_to), "act_from": _iso(t.act_from), "fc_to": _iso(t.fc_to),
                                     "done_rate": i["done_rate"], "status": i["status"], "is_critical": bool(t.is_critical)}})
            out = outside.get(u)
            if out:
                rows.append({"row_id": f"O:{d}:{u}", "parent_id": person["row_id"], "level": 2, "kind": "outside", "name": OUTSIDE_LABEL, "user_seq": u,
                             "dept_seq": d, "mh": round(out[0], 2), "mh_prov": out[1]})
            dept_row["mh"] += tm[0]
            dept_row["mh_prov"] = dept_row["mh_prov"] or tm[1]
            dept_row["task_cnt"] += len(open_items)
            dept_row["delay_cnt"] += delay
        dept_row["mh"] = round(dept_row["mh"], 2)
        mh_sum += dept_row["mh"]
        prov_any = prov_any or dept_row["mh_prov"]
    result["person_cnt"] = len(persons)

    no_person_filter = dept_seq is None and not name
    if with_unassigned and no_person_filter:
        rows += _unassigned(s, scope, lo, hi, unit_seq, only_open, info)
    if unreg and no_person_filter:
        g = {"row_id": "R", "parent_id": None, "level": 0, "kind": "unreg", "name": UNREG_LABEL, "mh": round(sum(v[0] for v in unreg.values()), 2),
             "mh_prov": any(v[1] for v in unreg.values())}
        rows.append(g)
        for emp, v in sorted(unreg.items()):
            rows.append({"row_id": f"R:{emp}", "parent_id": "R", "level": 1, "kind": "unreg_emp", "name": emp, "mh": round(v[0], 2), "mh_prov": v[1]})
        mh_sum += g["mh"]
        prov_any = prov_any or g["mh_prov"]
    result.update(rows=rows, mh_total=round(mh_sum, 2), has_provisional=prov_any)
    return result


def _unassigned(s: Session, scope: list[int], lo: date, hi: date, unit_seq: int | None, only_open: bool, info) -> list[dict[str, Any]]:
    """담당자가 없는 말단 작업을 `미배정` 묶음으로 모은다(06-08 규칙)."""
    from ..pj.models import WbTask, WbTaskAssign

    q = select(WbTask).where(WbTask.pjt_seq.in_(scope), WbTask.is_leaf == True,  # noqa: E712
                             WbTask.task_seq.not_in(select(WbTaskAssign.task_seq)), WbTask.task_name.is_not(None))
    q = q.where((WbTask.plan_to.is_(None)) | (WbTask.plan_to >= lo), (WbTask.plan_from.is_(None)) | (WbTask.plan_from <= hi))
    if unit_seq is not None:
        q = q.where(WbTask.unit_seq == unit_seq)
    items = []
    for t in s.scalars(q.order_by(WbTask.plan_from, WbTask.disp_id)):
        if code_name(t.task_type_cd, session=s) != "TASK":
            continue
        i = info(t)
        if only_open and i["done"]:
            continue
        items.append((t, i))
    if not items:
        return []
    out = [{"row_id": "N", "parent_id": None, "level": 0, "kind": "unassigned", "name": f"{UNASSIGNED_LABEL} ({len(items)}건)", "task_cnt": len(items),
            "delay_cnt": sum(1 for _, i in items if i["status"] == "지연")}]
    for t, i in items:
        out.append({"row_id": f"N:{t.task_seq}", "parent_id": "N", "level": 1, "kind": "unassigned_task", "name": f"{t.wbs_no or t.disp_id} {t.task_name}",
                    "task_seq": t.task_seq, "task_key": t.task_key, "disp_id": t.disp_id, "wbs_no": t.wbs_no, "pjt_seq": t.pjt_seq, "unit_seq": t.unit_seq,
                    "plan_days": t.plan_days, "plan_from": t.plan_from, "plan_to": t.plan_to, "done_rate": i["done_rate"], "status": i["status"],
                    "act_from": t.act_from, "fc_to": t.fc_to,
                    "bar": {"from": _iso(t.plan_from), "to": _iso(t.plan_to), "act_from": _iso(t.act_from), "fc_to": _iso(t.fc_to),
                            "done_rate": i["done_rate"], "status": i["status"], "is_critical": bool(t.is_critical)}})
    return out
