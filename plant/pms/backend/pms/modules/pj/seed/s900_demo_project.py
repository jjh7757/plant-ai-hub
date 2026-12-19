"""시연 프로젝트 `HRS-260202-001` 청솔복합 2단계 HRSG 제작 (시나리오 4.1·5절, 설계서 02 7.16절).

ERP가 IF-PMS-02로 **실제로 보낸 본문**(`demo_fixture/erp_outbox.json`의 `HRS-260202-001` 한 건, 2026-02-02 10:00)을 수신 처리에 넣어 프로젝트·호기 4기·납품품목을
만들고, PM이 PMO를 지정하고 팀을 꾸리고(02-03~), 표준 템플릿으로 WBS를 만들고(03-16) 02 7.16 ①의 조정을 저장한 뒤 초기계획 BL00을 저장한다.
다른 프로젝트 네 개(`BLR-260701-002`, `HRS-260901-001`, `HRS-261211-001`, 완료된 `HRS-250502-001`)의 IF-PMS-02·03도 ERP가 보낸 때에 `rp/s990`이 넣는다.
호기별 실적·게이트·이슈·NCR·Over-run·변경계획은 뒤 seed(`wk/s910`, `gr/s920`, `mf/s930`, `rp/s940`)가 사건 순서대로 이어 간다. 날짜는 모두 `pms.demo`(옮기기)로 쓴다.

견본을 다시 뽑는 명령(ERP 시연 seed를 고친 뒤): `plant/docs/시연-자료-대조.md` 4.3절.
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

PJT_NO = "HRS-260202-001"
PJT_NAME = "청솔복합 2단계 HRSG 제작"
UNIT_NO = [f"{PJT_NO}-0{i}" for i in range(1, 5)]
DUE = [(2026, 11, 15), (2027, 2, 28), (2027, 5, 31), (2027, 8, 31)]
STAGES = ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]

# 02 7.16 ①: 2026-02-16 PM이 저장 편집으로 조정한 날짜 (이 값들이 BL00이 된다). tests/pj/test_demo_case.py의 가정과 같다.
# 시나리오를 한 달 앞당기며 "달만 바꾸기"가 아니라 납품예정일(ERP, 말일)에서 거꾸로 센 달력 간격을 지키도록 옮겼다: 2호기 고압 모듈 줄은 31일
# (03-31 → 02-28), 3·4호기 후반 공정은 30일(06-30 → 05-31, 09-30 → 08-31). 그래야 기간(용접 57일·수압 5일 등)과 납기 여유(+16 → −5 → +9, +12·+7)가 그대로다
BL00_EDITS = {
    "[2호기] 가공품 입고": ((2026, 11, 30), (2026, 11, 30)),
    "[2호기] 고압 튜브 벤딩·핀 가공": ((2026, 10, 23), (2026, 11, 19)),
    "[2호기] 고압 모듈 조립 (헤더 취부)": ((2026, 12, 4), (2026, 12, 17)),
    "[2호기] 고압 모듈 용접": ((2026, 11, 20), (2027, 1, 15)),
    "[2호기] 고압 모듈 비파괴검사(RT)": ((2027, 1, 18), (2027, 1, 22)),
    "[2호기] 수압시험": ((2027, 1, 25), (2027, 1, 29)),
    "[2호기] 최종검사(발주처 입회)": ((2027, 1, 30), (2027, 2, 1)),
    "[2호기] 도장·포장": ((2027, 2, 2), (2027, 2, 11)),
    "[2호기] 출하": ((2027, 2, 12), (2027, 2, 12)),
    "[2호기] 현장 인도 확인": ((2027, 2, 22), (2027, 2, 28)),
    "[1호기] 출하": ((2026, 11, 15), (2026, 11, 15)),
    "[3호기] 수압시험": ((2027, 5, 1), (2027, 5, 5)), "[3호기] 최종검사(발주처 입회)": ((2027, 5, 6), (2027, 5, 8)),
    "[3호기] 도장·포장": ((2027, 5, 9), (2027, 5, 18)), "[3호기] 출하": ((2027, 5, 19), (2027, 5, 19)),
    "[4호기] 수압시험": ((2027, 7, 31), (2027, 8, 4)), "[4호기] 최종검사(발주처 입회)": ((2027, 8, 5), (2027, 8, 7)),
    "[4호기] 도장·포장": ((2027, 8, 8), (2027, 8, 17)), "[4호기] 출하": ((2027, 8, 24), (2027, 8, 24)),
    "제작 점검(GR4)": ((2027, 7, 27), (2027, 7, 27)),
    # 04 4.6 게이트 계획일(GR1 03-27, GR2 07-28, GR3 2027-04-27, GR4 07-27, GR5 08-10, GR6 08-31)
    "착수 검토(GR1)": ((2026, 2, 27), (2026, 2, 27)), "설계 검토(GR2)": ((2026, 7, 28), (2026, 7, 28)),
    "조달 점검(GR3)": ((2027, 4, 27), (2027, 4, 27)), "출하 전 검사(GR5)": ((2027, 8, 10), (2027, 8, 10)), "납품 확인(GR6)": ((2027, 8, 31), (2027, 8, 31)),
}
# 3·4호기는 시차를 두고 제작한다(시나리오 4.1절). 템플릿은 호기마다 같은 날짜를 주므로 PM이 호기별로 옮긴 날 수(가정): (3호기, 4호기).
# 드럼 제작은 먼저 만들어 둔다(3호기 드럼은 템플릿 일정 그대로 끝남 = 3호기 제작 완료율이 작게 나온다). BL00_EDITS에 날짜가 있는 행은 그 날짜가 우선이다.
UNIT_SHIFT = {"[3호기]": 192, "[4호기]": 284}
UNIT_SHIFT_EXCEPT = {"[3호기] 드럼 제작": 0, "[3호기] 가공품 입고": 0, "[4호기] 드럼 제작": 0, "[4호기] 가공품 입고": 200}
# 공정 구분 → 담당자(가정 2). 게이트 작업은 담당자가 없다
OWNER_BY_PROC = {"설계": "160021", "구매": "200031", "조립": "170031", "출하": "170031", "용접": "190027", "검사": "210044", "기타": "150012"}


def erp_create_body() -> dict:
    """ERP가 이 프로젝트에 대해 실제로 보낸 IF-PMS-02 본문(견본 파일의 한 건)."""
    return demo.erp_fixture("IF-PMS-02", key=PJT_NO)[0]["payload"]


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
    # ---- 2026-02-02 ERP 확정 → IF-PMS-02
    row = demo.erp_fixture("IF-PMS-02", key=PJT_NO)[0]
    with demo.at(*demo.fixture_time(row)):
        demo.receive_fixture(s, row)
    p = project(s)
    pm_no = "150012"

    # ---- 2026-02-03 PM이 PMO 지정
    with demo.at(d(2026, 2, 3), "09:30"), demo.as_user(s, pm_no):
        set_pmo(s, p, "080003", pm_no)

    # ---- 2026-02-16 팀 구성 → 템플릿에서 WBS 만들기 → 02 7.16 ① 조정 저장 → 초기계획 BL00
    with demo.at(d(2026, 2, 16), "09:00"), demo.as_user(s, pm_no) as pm:
        for emp in ("200031", "190027", "210044"):
            add_member(s, p, emp, ["팀원"], pm_no)
        unit_seqs = [u["unit_seq"] for u in pj_services_units(s, p.pjt_seq)]
        tmpl = s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)"))
        stage_seqs = [s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == n)) for n in STAGES]
        # PL 두 명은 STAGE 행이 생긴 뒤 맡긴 범위를 정해야 해서 먼저 팀원으로 넣고 아래에서 역할·범위를 더한다
        add_member(s, p, "160021", ["팀원"], pm_no)
        add_member(s, p, "170031", ["팀원"], pm_no)
        res = create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=tmpl, stage_seqs=stage_seqs, start_date=d(2026, 2, 2), unit_seqs=unit_seqs,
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

    with demo.at(d(2026, 2, 16), "10:00"), demo.as_user(s, pm_no) as pm:
        b0 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        if b0["bl_no"] != "BL00":
            raise RuntimeError(f"초기계획 번호가 BL00이 아닙니다: {b0['bl_no']}")
        demo.close_outbox(s)


def pj_services_units(s, pjt_seq: int) -> list[dict]:
    from pms.modules.mf import services as mf

    return mf.list_units(s, pjt_seq=pjt_seq)
