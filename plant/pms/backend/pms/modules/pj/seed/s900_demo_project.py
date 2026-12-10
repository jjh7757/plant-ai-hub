"""시연 프로젝트 `HRS-260302-001` 청솔복합 2단계 HRSG 제작 (시나리오 4.1·5절, 설계서 02 7.16절).

ERP가 IF-PMS-02로 보낸 본문을 수신 처리에 넣어 프로젝트·호기 4기·납품품목을 만들고(2026-03-02), PM이 PMO를 지정하고 팀을 꾸리고(03-03~),
표준 템플릿으로 WBS를 만들고(03-16) 02 7.16 ①의 조정을 저장한 뒤 초기계획 BL00을 저장한다. 호기별 실적·게이트·이슈·NCR·Over-run·변경계획은
뒤 seed(`wk/s910`, `gr/s920`, `mf/s930`, `rp/s940`)가 사건 순서대로 이어 간다. 날짜는 모두 `pms.demo`(옮기기)로 쓴다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.codes import code

from pms import demo
from pms.demo import d

from .. import baseline, edit, lock, services as pj_services, team as tm
from ..history import History
from ..models import PjPlScope, PjProject, WbStage, WbTask, WbTemplate
from ..template import create_wbs_from_template
from ...sy.services import audit, nt_put

ORDER = 900

PJT_NO = "HRS-260302-001"
PJT_NAME = "청솔복합 2단계 HRSG 제작"
UNIT_NO = [f"{PJT_NO}-0{i}" for i in range(1, 5)]
DUE = [(2026, 12, 15), (2027, 3, 31), (2027, 6, 30), (2027, 9, 30)]
STAGES = ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]

# 02 7.16 ①: 2026-03-16 PM이 저장 편집으로 조정한 날짜 (이 값들이 BL00이 된다). tests/pj/test_demo_case.py의 가정과 같다
BL00_EDITS = {
    "[2호기] 가공품 입고": ((2026, 12, 31), (2026, 12, 31)),
    "[2호기] 고압 튜브 벤딩·핀 가공": ((2026, 11, 23), (2026, 12, 20)),
    "[2호기] 고압 모듈 조립 (헤더 취부)": ((2027, 1, 4), (2027, 1, 17)),
    "[2호기] 고압 모듈 용접": ((2026, 12, 21), (2027, 2, 15)),
    "[2호기] 고압 모듈 비파괴검사(RT)": ((2027, 2, 18), (2027, 2, 22)),
    "[2호기] 수압시험": ((2027, 2, 25), (2027, 3, 1)),
    "[2호기] 최종검사(발주처 입회)": ((2027, 3, 2), (2027, 3, 4)),
    "[2호기] 도장·포장": ((2027, 3, 5), (2027, 3, 14)),
    "[2호기] 출하": ((2027, 3, 15), (2027, 3, 15)),
    "[2호기] 현장 인도 확인": ((2027, 3, 25), (2027, 3, 31)),
    "[1호기] 출하": ((2026, 12, 15), (2026, 12, 15)),
    "[3호기] 수압시험": ((2027, 5, 31), (2027, 6, 4)), "[3호기] 최종검사(발주처 입회)": ((2027, 6, 5), (2027, 6, 7)),
    "[3호기] 도장·포장": ((2027, 6, 8), (2027, 6, 17)), "[3호기] 출하": ((2027, 6, 18), (2027, 6, 18)),
    "[4호기] 수압시험": ((2027, 8, 30), (2027, 9, 3)), "[4호기] 최종검사(발주처 입회)": ((2027, 9, 4), (2027, 9, 6)),
    "[4호기] 도장·포장": ((2027, 9, 7), (2027, 9, 16)), "[4호기] 출하": ((2027, 9, 23), (2027, 9, 23)),
    "제작 점검(GR4)": ((2027, 8, 27), (2027, 8, 27)),
    # 04 4.6 게이트 계획일(GR1 03-27, GR2 08-28, GR3 2027-05-28, GR4 08-27, GR5 09-10, GR6 09-30)
    "착수 검토(GR1)": ((2026, 3, 27), (2026, 3, 27)), "설계 검토(GR2)": ((2026, 8, 28), (2026, 8, 28)),
    "조달 점검(GR3)": ((2027, 5, 28), (2027, 5, 28)), "출하 전 검사(GR5)": ((2027, 9, 10), (2027, 9, 10)), "납품 확인(GR6)": ((2027, 9, 30), (2027, 9, 30)),
}
# 3·4호기는 시차를 두고 제작한다(시나리오 4.1절). 템플릿은 호기마다 같은 날짜를 주므로 PM이 호기별로 옮긴 날 수(가정): (3호기, 4호기).
# 드럼 제작은 먼저 만들어 둔다(3호기 드럼은 템플릿 일정 그대로 끝남 = 3호기 제작 완료율이 작게 나온다). BL00_EDITS에 날짜가 있는 행은 그 날짜가 우선이다.
UNIT_SHIFT = {"[3호기]": 192, "[4호기]": 284}
UNIT_SHIFT_EXCEPT = {"[3호기] 드럼 제작": 0, "[3호기] 가공품 입고": 0, "[4호기] 드럼 제작": 0, "[4호기] 가공품 입고": 200}
# 공정 구분 → 담당자(가정 2). 게이트 작업은 담당자가 없다
OWNER_BY_PROC = {"설계": "160021", "구매": "200031", "조립": "170031", "출하": "170031", "용접": "190027", "검사": "210044", "기타": "150012"}


def erp_create_body() -> dict:
    """ERP `build_create_payload`가 보내는 모양(키·중첩·날짜 글·정수 등급)."""
    units = [{"unit_order": i + 1, "unit_no": UNIT_NO[i], "unit_name": f"{PJT_NAME} {i + 1}호기", "deliv_plan_date": d(*DUE[i]).isoformat()}
             for i in range(4)]
    items = [{"serl": i + 1, "deliv_plan_date": d(*DUE[i]).isoformat(), "item_no": UNIT_NO[i], "item_name": f"{PJT_NAME} {i + 1}호기", "spec": None,
              "unit_no": UNIT_NO[i], "qty": 1, "non_sales_yn": False} for i in range(4)]
    return {"pjt_no": PJT_NO, "rev": "00", "pjt_name": PJT_NAME, "type": {"type_seq": None, "type_name": "HRSG 제작(납품기준)"},
            "sales_basis": {"code": "7001001", "name": "납품기준"}, "cust": {"cust_cd": "C00001", "cust_name": "청솔에너지(주)"},
            "dom_exp": {"code": "1103001", "name": "국내"}, "plan_from": d(2026, 3, 2).isoformat(), "plan_to": d(2027, 9, 30).isoformat(),
            "contract_from": d(2026, 3, 2).isoformat(), "contract_to": d(2027, 12, 31).isoformat(), "resp_dept_cd": "D310",
            "resp_emp_no": "070002", "pm_emp_no": "150012", "deliv_items": items, "units": units, "sec_grade": 3, "data_origin": 1,
            "changed_at": f"{d(2026, 3, 2).isoformat()}T10:00:00"}


def project(s) -> PjProject:
    return s.scalars(select(PjProject).where(PjProject.erp_pjt_no == PJT_NO)).one()


def tasks_by_name(s, pjt_seq: int) -> dict[str, WbTask]:
    return {t.task_name: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq)) if t.task_name}


def stage_tasks(s, pjt_seq: int) -> dict[str, WbTask]:
    """STAGE 행: 표준 STAGE 이름 → 작업."""
    from ..models import WbStage

    names = {x.stage_seq: x.stage_name for x in s.scalars(select(WbStage))}
    stage_type = code("2004", "STAGE", session=s)
    return {names[t.stage_seq]: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq, WbTask.stage_seq.is_not(None),
                                                                           WbTask.task_type_cd == stage_type))}


def tasks_by_no(s, pjt_seq: int) -> dict[str, WbTask]:
    return {t.wbs_no: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq)) if t.wbs_no}


def wbs_rows(s, pjt_seq: int) -> list[dict]:
    """저장된 표를 `save_tasks`가 받는 전체 행 목록으로(고쳐서 다시 보내는 용도)."""
    from ..wbs import get_wbs

    out = []
    for r in get_wbs(s, pjt_seq=pjt_seq)[1:]:
        row = {"task_key": r["task_key"], "parent": r["parent_key"] if r["depth"] > 1 else None, "task_type": r["task_type"]}
        if r["task_type"] == "STAGE":
            row["stage_seq"] = r["stage_seq"]
        out.append(row)
    return out


def add_member(s, p: PjProject, emp_no: str, roles: list[str], actor_no: str, *, scope_tasks: list[WbTask] | None = None, source: str = "화면") -> None:
    """02-05 팀 구성의 멤버 추가(`TeamScreen._add`와 같은 처리: 역할·맡긴 범위·히스토리·감사·`PJ-TEAM-ADD`)."""
    from ...sy.models import SyUser

    user_seq = demo.uid(s, emp_no)
    u = s.get(SyUser, user_seq)
    m = tm.ensure_member(s, p.pjt_seq, user_seq, source)
    for r in roles:
        tm.add_role(s, m, r)
    for t in scope_tasks or []:
        s.add(PjPlScope(team_seq=m.team_seq, task_seq=t.task_seq))
    s.flush()
    actor = s.get(SyUser, demo.uid(s, actor_no)).user_name
    label = f"{u.user_name}({emp_no})"
    h = History(s, p.pjt_seq, demo.uid(s, actor_no), "화면")
    h.add("팀 구성", "멤버 추가", after=f"{label}: {', '.join(roles)}")
    audit("프로젝트역할변경", "pj_team", m.team_seq, f"{p.erp_pjt_no} {label}", None, {"roles": roles}, pjt_seq=p.pjt_seq, session=s)
    nt_put("PJ-TEAM-ADD", [user_seq], {"pjt_seq": p.pjt_seq, "ref_table": "pj_team", "ref_seq": m.team_seq},
           {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "actor_name": actor, "roles": ", ".join(roles), "pjt_seq": p.pjt_seq},
           dedup_key=f"{p.pjt_seq}:{user_seq}:{m.team_seq}", session=s)


def set_pmo(s, p: PjProject, emp_no: str, actor_no: str) -> None:
    """02-04 PMO 지정(`BasicScreen._set_pmo`와 같은 처리)."""
    from ...sy.models import SyUser

    new = demo.uid(s, emp_no)
    u = s.get(SyUser, new)
    p.pmo_user_seq = new
    label = f"{u.user_name}({emp_no})"
    h = History(s, p.pjt_seq, demo.uid(s, actor_no), "화면")
    h.add("프로젝트 정보", "PMO", before=None, after=label)
    h.add("팀 구성", "역할", before=None, after=f"{label}: PMO")
    m = tm.ensure_member(s, p.pjt_seq, new, "화면")
    if tm.add_role(s, m, "PMO"):
        actor = s.get(SyUser, demo.uid(s, actor_no)).user_name
        nt_put("PJ-TEAM-ADD", [new], {"pjt_seq": p.pjt_seq, "ref_table": "pj_team", "ref_seq": m.team_seq},
               {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "actor_name": actor, "roles": "PMO", "pjt_seq": p.pjt_seq},
               dedup_key=f"{p.pjt_seq}:{new}:PMO", session=s)
    audit("프로젝트역할변경", "pj_project", p.pjt_seq, f"{p.erp_pjt_no} PMO", {"pmo": None}, {"pmo": label}, pjt_seq=p.pjt_seq, session=s)
    s.flush()


def run(s) -> None:
    # ---- 2026-03-02 ERP 확정 → IF-PMS-02
    with demo.at(d(2026, 3, 2), "10:00"):
        out = demo.receive(s, "IF-PMS-02", erp_create_body())
        if out.errors:
            raise RuntimeError(f"IF-PMS-02 오류: {out.errors}")
    p = project(s)
    pm_no = "150012"

    # ---- 2026-03-03 PM이 PMO 지정
    with demo.at(d(2026, 3, 3), "09:30"), demo.as_user(s, pm_no):
        set_pmo(s, p, "080003", pm_no)

    # ---- 2026-03-16 팀 구성 → 템플릿에서 WBS 만들기 → 02 7.16 ① 조정 저장 → 초기계획 BL00
    with demo.at(d(2026, 3, 16), "09:00"), demo.as_user(s, pm_no) as pm:
        for emp in ("200031", "190027", "210044"):
            add_member(s, p, emp, ["팀원"], pm_no)
        unit_seqs = [u["unit_seq"] for u in pj_services_units(s, p.pjt_seq)]
        tmpl = s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)"))
        stage_seqs = [s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == n)) for n in STAGES]
        # PL 두 명은 STAGE 행이 생긴 뒤 맡긴 범위를 정해야 해서 먼저 팀원으로 넣고 아래에서 역할·범위를 더한다
        add_member(s, p, "160021", ["팀원"], pm_no)
        add_member(s, p, "170031", ["팀원"], pm_no)
        res = create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=tmpl, stage_seqs=stage_seqs, start_date=d(2026, 3, 2), unit_seqs=unit_seqs,
                                       user_seq=pm, session_id="DEMO")
        if res["row_count"] != 113 or res["module_count"] != 12:
            raise RuntimeError(f"템플릿 생성 결과가 다릅니다: {res['row_count']}행 {res['module_count']}모듈")
        # 작업 키를 WBS 번호로 만든 규칙 값으로 바꾼다(네 시스템의 시연 seed가 같은 작업을 가리키도록. `demo.fix_task_keys`)
        if demo.fix_task_keys(s, p.pjt_seq, PJT_NO) != 113:
            raise RuntimeError("작업 키를 규칙 값으로 바꾼 행 수가 113이 아닙니다")
        p = project(s)
        by_name = tasks_by_name(s, p.pjt_seq)
        stage_by_name = stage_tasks(s, p.pjt_seq)
        design, make = stage_by_name["설계"], stage_by_name["제작"]
        for emp, t in (("160021", design), ("170031", make)):
            m = tm.member_of(s, p.pjt_seq, demo.uid(s, emp))
            tm.add_role(s, m, "PL")
            s.add(PjPlScope(team_seq=m.team_seq, task_seq=t.task_seq))
        h = History(s, p.pjt_seq, pm, "화면")
        h.add("팀 구성", "역할", before="한지우(160021): 팀원", after="한지우(160021): 팀원, PL")
        h.add("팀 구성", "맡긴 범위", after=f"한지우: STAGE {design.disp_id} 설계")
        h.add("팀 구성", "역할", before="오세훈(170031): 팀원", after="오세훈(170031): 팀원, PL")
        h.add("팀 구성", "맡긴 범위", after=f"오세훈: STAGE {make.disp_id} 제작")
        s.flush()

        # 02-06 편집: 날짜 조정 + 담당자 배정(가정 2)
        rows = wbs_rows(s, p.pjt_seq)
        idx = {r["task_key"]: r for r in rows}
        for t in by_name.values():
            name = t.task_name
            if name in BL00_EDITS:
                a, b = BL00_EDITS[name]
                idx[t.task_key]["plan_from"], idx[t.task_key]["plan_to"] = d(*a), d(*b)
        for t_ in by_name.values():  # 호기별 시차(UNIT_SHIFT)
            name = t_.task_name or ""
            if name in BL00_EDITS or not t_.is_leaf or t_.plan_from is None:
                continue
            for pre, days in UNIT_SHIFT.items():
                if name.startswith(pre):
                    days = UNIT_SHIFT_EXCEPT.get(name, days)
                    idx[t_.task_key]["plan_from"] = t_.plan_from + timedelta(days=days)
                    idx[t_.task_key]["plan_to"] = t_.plan_to + timedelta(days=days)
        proc_name = {code("2006", n, session=s): n for n in OWNER_BY_PROC}
        gate_flag = code("2005", "Key", session=s)
        for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)):
            if t.is_leaf and t.task_flag_cd != gate_flag and t.proc_cd in proc_name:
                emp = OWNER_BY_PROC[proc_name[t.proc_cd]]
                idx[t.task_key]["assignees"] = [{"user_seq": demo.uid(s, emp), "unit_pct": 100, "is_main": True}]
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=None, user_seq=pm, session_id="DEMO")
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm, session_id="DEMO")

    with demo.at(d(2026, 3, 16), "10:00"), demo.as_user(s, pm_no) as pm:
        b0 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        if b0["bl_no"] != "BL00":
            raise RuntimeError(f"초기계획 번호가 BL00이 아닙니다: {b0['bl_no']}")
        demo.close_outbox(s)


def pj_services_units(s, pjt_seq: int) -> list[dict]:
    from pms.modules.mf import services as mf

    return mf.list_units(s, pjt_seq=pjt_seq)
