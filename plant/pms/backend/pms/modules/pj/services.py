"""02 프로젝트와 일정이 다른 모듈에 제공하는 처리 (PMS 02 9.2절 표 전부).

모두 PMS 안의 함수 호출이고 **부른 쪽 트랜잭션 안에서** 돈다(커밋하지 않는다). 첫 인자는 SQLAlchemy 세션 `s`, 나머지는 이름 있는 인자다.
출력은 JSON으로 바꿀 수 있는 값(`dict`·`list`·`int`·`float`·`str`·`bool`·`None`)과 `date`·`datetime`이다. 진척률·완료율은 `float`(소수 첫째 자리).
코드값은 `…_cd`(코드)와 `…`(이름) 한 쌍으로 준다. 거부는 예외로 던진다(`plant_common.errors`의 `NotFound`·`Conflict`·`Invalid`, 각 독스트링에 적음).

본문을 쓴 처리: 위 표의 처리 전부(`@pending`이 남은 것은 2차인 `insert_tasks`뿐). 계산 본문은 같은 폴더의 `wbs`·`schedule`·`status`·`views`·`draft` 모듈에 있고
이 파일은 서명과 독스트링(부르는 쪽이 믿는 계약)을 가진다. 화면이 부르는 새 처리(`save_tasks`, `create_wbs_from_template`, `save_baseline`, 잠금, 비교 등)는
이 파일 맨 아래에서 다시 내보낸다(설계서 02 12.1절 표).

검색 제공(`@search_provider('프로젝트')`·`('작업')`)은 `search.py`, ERP 연동 수신은 `erp_sync.py`·`interfaces/projects.py`, 화면은 `screens/`.
아직 만들지 않은 것: 화면 부품 02-07 작업 상세 창(작업 화면 묶음).

다른 모듈의 처리는 함수 안에서 늦게 import해 부른다(상대 모듈이 아직 없어도 이 파일이 import되게).
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import NotFound

from ...pending import pending
from ..sy.models import SyUser
from .models import (
    PjProgram, PjProject, PjStatusHist, PjType, WbBaseline, WbBaselineTask, WbStage, WbTask, WbTaskAssign,
)


def _name(cd: str | None, s: Session) -> str | None:
    return code_name(cd, session=s) if cd else None


def _user_names(s: Session, user_seqs) -> dict[int, str]:
    ids = {u for u in user_seqs if u}
    if not ids:
        return {}
    return {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids)))}


# ---------------------------------------------------------------- 작업 실적·판정 값 반영 (03이 부른다)


def update_task_actual(s: Session, *, task_key: str, act_from: date | None, act_to: date | None, done_rate: int | None,
                       status_cd: str | None, prog_status_cd: str | None, source: str, src_key: int | str | None,
                       by_user_seq: int) -> dict:
    """02 9.2절 `update_task_actual` (7.3·7.5·7.10·7.11절). 말단 작업 한 행의 실적과 상태 칸을 쓴다.

    부르는 쪽: 03 작업 승인(IF-PMS-06 승인 포함), 03 `작업시작`, 03 `wk_apply_actual`(04 게이트 판정, 출처 `게이트`).

    입력: `task_key`(말단 작업 키), `act_from`·`act_to`(실적시작·실적완료, 없으면 None), `done_rate`(정수 0~100),
    `status_cd`(03 작업 상태 코드)·`prog_status_cd`(03 작업상태 코드), `source`(`"승인"`·`"작업시작"`·`"게이트"`),
    `src_key`(03 원천 키: 승인 요청 키, `작업시작`이면 03 이력 키), `by_user_seq`(처리자).

    하는 일: 같은 `src_key`가 이미 반영돼 있으면(`wb_task.act_src_req_seq`) 무시한다. `작업시작`이면 실적시작만 바꾸고 완료율·실적완료는
    그대로 둔다. 이어서 `recalc_summary`, `recalc_forecast`, 프로젝트 상태 판정(7.10절), 히스토리 `실적 반영`(원천 남김).

    출력(dict): `updated_rows`(int, 같은 원천 키라 무시했으면 0), `project_done_rate`(float, PROJECT 행 완료율),
    `current_stage`(`{"task_seq", "stage_seq", "stage_name"}` 또는 None), `project_status_cd`·`project_status`(판정 상태 코드·이름).
    거부(예외): 없는 작업 `NotFound`, 요약 행(`Invalid`)·종료된 프로젝트(`Conflict`).
    같은 원천 키(`source`, `src_key`)는 히스토리 `실적 반영`에 남아 있는지로 가려 무시한다(출력 `updated_rows` 0, 나머지는 지금 값).
    """
    from . import status

    return status.update_task_actual(s, task_key=task_key, act_from=act_from, act_to=act_to, done_rate=done_rate, status_cd=status_cd,
                                     prog_status_cd=prog_status_cd, source=source, src_key=src_key, by_user_seq=by_user_seq)


def apply_task_states(s: Session, *, pjt_seq: int, states: list[tuple[str, str | None, str | None]]) -> int:
    """02 9.2절 `apply_task_states`. 03이 판정한 상태 값을 화면용 칸에 받아 둔다.

    부르는 쪽: 03 `WK.DELAY.JUDGE`, 03 `wk_rejudge`.

    입력: `pjt_seq`, `states` = `[(task_key, status_cd, prog_status_cd), …]`(말단·요약 모두).
    하는 일: `wb_task.status_cd`·`prog_status_cd`만 쓴다. 실적·계획·예상은 건드리지 않고 히스토리도 남기지 않는다.
    출력: 값이 실제로 바뀐 행 수(int).
    """
    from . import status

    return status.apply_task_states(s, pjt_seq=pjt_seq, states=states)


def recalc_summary(s: Session, *, pjt_seq: int, task_keys: list[str] | None = None) -> int:
    """02 9.2절 `recalc_summary` (7.3절). 요약 행(PROJECT·STAGE·모듈·TASK 아래 묶음)의 계획·가중치·계획공수·완료율·실적일을 하위 말단에서 다시 센다.

    부르는 쪽: 이 문서 안(편집 저장, `update_task_actual`, 작업 삭제).
    입력: `pjt_seq`, `task_keys`(선택. 바뀐 말단 작업 키 목록. 주면 그 말단의 조상만, 없으면 프로젝트 전체).
    출력: 값이 바뀐 요약 행 수(int).
    """
    from . import wbs

    return wbs.recalc_summary(s, pjt_seq=pjt_seq, task_keys=task_keys)


def recalc_forecast(s: Session, *, pjt_seq: int, base_date: date | None = None) -> dict:
    """02 9.2절 `recalc_forecast` (7.5·7.6절). 예상시작·예상완료·전체 여유 일수·크리티컬을 쓴다. PMS의 유일한 예상 일정 원천이다.

    부르는 쪽: 03 Over-run 등록·대체·취소·계획반영, 05 `save_units`(납품예정일·호기 변경), 이 문서의 `PJ.FORECAST` 배치·편집 저장·
    기준선 저장·`update_task_actual`.
    입력: `pjt_seq`, `base_date`(기준일, 기본 오늘 `clock.today()`).
    출력(dict): `changed_rows`(int, 바뀐 작업 행 수), `project_fc_finish`(date, PROJECT 행 예상완료),
    `units`(list, 호기별 출하 마일스톤. 항목 모양은 `unit_forecast`와 같다: `unit_seq`, `task_key`, `plan_to`, `fc_to`, `due_date`,
    `due_float`, `forecast_at`).
    프로젝트가 홀드·종료면 계산하지 않고 저장된 값을 그대로 돌려준다(7.5절).
    """
    from . import schedule

    return schedule.recalc_forecast(s, pjt_seq=pjt_seq, base_date=base_date)


def _unit_due_dates(s: Session, pjt_seq: int) -> dict[int, date | None]:
    """05 `list_units(pjt_seq=…)`가 주는 현재 납품예정일(`unit_seq` → `due_date`). 05가 아직 없으면 빈 값."""
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return {}
    return {u["unit_seq"]: u.get("due_date") for u in (mf.list_units(s, pjt_seq=pjt_seq) or [])}


def unit_forecast(s: Session, *, pjt_seq: int) -> list[dict]:
    """02 9.2절 `unit_forecast` (7.6절). 호기마다 출하 마일스톤의 예상 값을 **저장된 대로 읽기만** 한다(`recalc_forecast`가 남긴 값).

    부르는 쪽: 05 납기 판정(`MF.DAILY`, 05-09), 06 대시보드. 입력: `pjt_seq`.
    출력(list[dict], `unit_seq` 순): `unit_seq`, `task_key`(출하 마일스톤), `plan_to`(계획완료), `fc_to`(예상완료. 끝났으면 실적완료),
    `is_done`(bool), `due_date`(05의 현재 납품예정일, 05가 없으면 None), `due_float`(int, 납기 여유 = `due_date` − `fc_to` 일수.
    납품예정일이 없으면 None), `forecast_at`(datetime, 프로젝트의 마지막 `recalc_forecast` 시각).
    출하 마일스톤 = 작업 행 중 마일스톤이고 공정 구분이 `출하`이며 호기가 있는 행.
    """
    proj = s.get(PjProject, pjt_seq)
    if proj is None:
        raise NotFound("프로젝트를 찾을 수 없습니다.")
    ship = code("2006", "출하", session=s)
    rows = s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq, WbTask.is_milestone.is_(True), WbTask.proc_cd == ship,
                                          WbTask.unit_seq.is_not(None)).order_by(WbTask.unit_seq, WbTask.task_seq)).all()
    due = _unit_due_dates(s, pjt_seq)
    out = []
    for t in rows:
        done = t.act_to is not None
        fc_to = t.act_to if done else t.fc_to
        d = due.get(t.unit_seq)
        out.append({"unit_seq": t.unit_seq, "task_key": t.task_key, "plan_to": t.plan_to, "fc_to": fc_to, "is_done": done,
                    "due_date": d, "due_float": (d - fc_to).days if d and fc_to else None, "forecast_at": proj.forecast_at})
    return out


# ---------------------------------------------------------------- 프로젝트 상태


def judge_project_status(s: Session, *, pjt_seq: int | None = None, reason: str = "판정 배치", by_user_seq: int | None = None,
                         base_date: date | None = None) -> dict:
    """02 9.2절 `judge_project_status` (7.10·7.11절). 판정 상태를 다시 정하고 현재 STAGE도 다시 정한다.

    부르는 쪽: 이 문서의 `PJ.STATUS` 배치, 03 승인 처리의 재판정 뒤.
    입력: `pjt_seq`(None이면 관리 상태가 종료가 아닌 모든 프로젝트).
    하는 일: 값이 바뀔 때만 `pj_status_hist`에 한 줄을 남기고 앞 줄의 `ended_at`을 채운다.
    출력(dict): `results`(list, 프로젝트마다 `{"pjt_seq", "from_status_cd", "from_status", "to_status_cd", "to_status", "changed"(bool),
    "current_stage_task_seq"}`. `pjt_seq`를 주면 한 줄), `changed_count`(int, 판정 상태가 바뀐 프로젝트 수).
    덧붙인 선택 인자: `reason`(코드 2013 이름. 기본 `판정 배치`, 실적 반영 뒤 `실적 반영`, 기준선 저장 뒤 `기준선 저장`, ERP 처리 뒤 `ERP 완료` 등),
    `by_user_seq`(이력의 처리자. 없으면 `SYSTEM`, 사유가 `ERP …`면 `SYSTEM-ERP`), `base_date`(03 판정을 읽는 기준일, 기본 오늘).
    """
    from . import status

    return status.judge_project_status(s, pjt_seq=pjt_seq, reason=reason, by_user_seq=by_user_seq, base_date=base_date)


# ---------------------------------------------------------------- 기준선


def _head(b: WbBaseline, s: Session) -> dict:
    return {"bl_seq": b.bl_seq, "pjt_seq": b.pjt_seq, "bl_no": b.bl_no, "bl_kind_cd": b.bl_kind_cd, "bl_kind": _name(b.bl_kind_cd, s),
            "bl_name": b.bl_name, "description": b.description, "reason_cd": b.reason_cd, "reason_text": b.reason_text,
            "catchup_seq": b.catchup_seq, "saved_by": b.saved_by, "saved_at": b.saved_at, "act_dept_seq": b.act_dept_seq,
            "plan_from": b.plan_from, "plan_to": b.plan_to, "task_count": b.task_count, "snap_seq": b.snap_seq,
            "if_outbox_seq": b.if_outbox_seq}


def get_baseline(s: Session, *, pjt_seq: int, which: str = "현재") -> dict:
    """02 9.2절 `get_baseline` (6.5절). 기준선 머리와 작업 행을 돌려준다. 읽기만 한다.

    부르는 쪽: 03 지연 판정·계획 진척률(읽기로 `wb_baseline_task`를 직접 써도 된다), 06.
    입력: `pjt_seq`, `which` = `"초기"`(종류가 초기계획인 기준선, `BL00`) / `"현재"`(가장 최근 기준선. 기본) / `bl_no`(예 `"BL01"`).
    출력(dict): `head`(기준선 머리 dict 또는 없으면 None), `tasks`(list, `disp_id` 순. 기준선을 저장할 때의 작업 행 전부, 그 뒤 지운 작업도 남아 있다).
    - `head` 키: `bl_seq`, `pjt_seq`, `bl_no`, `bl_kind_cd`, `bl_kind`, `bl_name`, `description`, `reason_cd`, `reason_text`, `catchup_seq`,
      `saved_by`, `saved_at`, `act_dept_seq`, `plan_from`, `plan_to`, `task_count`, `snap_seq`, `if_outbox_seq`.
    - `tasks` 키: `task_key`, `parent_key`, `wbs_no`, `disp_id`, `task_name`, `task_type_cd`, `task_type`, `task_flag_cd`, `task_flag`, `proc_cd`, `proc`,
      `stage_seq`, `unit_seq`, `erp_unit_no`, `dept_seq`, `is_milestone`, `is_leaf`, `plan_from`, `plan_to`, `plan_days`, `weight_days`.
    기준선이 없으면 `{"head": None, "tasks": []}`.
    """
    q = select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq)
    if which == "초기":
        b = s.scalars(q.where(WbBaseline.bl_kind_cd == code("2008", "초기계획", session=s)).order_by(WbBaseline.bl_seq)).first()
    elif which == "현재":
        cur = s.scalar(select(PjProject.current_bl_seq).where(PjProject.pjt_seq == pjt_seq))
        b = s.get(WbBaseline, cur) if cur else None
        if b is None or b.pjt_seq != pjt_seq:
            b = s.scalars(q.order_by(WbBaseline.bl_no.desc())).first()
    else:
        b = s.scalars(q.where(WbBaseline.bl_no == which)).first()
    if b is None:
        return {"head": None, "tasks": []}
    rows = s.scalars(select(WbBaselineTask).where(WbBaselineTask.bl_seq == b.bl_seq)
                     .order_by(WbBaselineTask.disp_id, WbBaselineTask.task_key)).all()
    tasks = [{"task_key": t.task_key, "parent_key": t.parent_key, "wbs_no": t.wbs_no, "disp_id": t.disp_id, "task_name": t.task_name,
              "task_type_cd": t.task_type_cd, "task_type": _name(t.task_type_cd, s), "task_flag_cd": t.task_flag_cd,
              "task_flag": _name(t.task_flag_cd, s), "proc_cd": t.proc_cd, "proc": _name(t.proc_cd, s), "stage_seq": t.stage_seq,
              "unit_seq": t.unit_seq, "erp_unit_no": t.erp_unit_no, "dept_seq": t.dept_seq, "is_milestone": bool(t.is_milestone),
              "is_leaf": bool(t.is_leaf), "plan_from": t.plan_from, "plan_to": t.plan_to, "plan_days": t.plan_days,
              "weight_days": t.weight_days} for t in rows]
    return {"head": _head(b, s), "tasks": tasks}


def list_baselines(s: Session, *, pjt_seq: int) -> list[dict]:
    """02 9.2절 `list_baselines` (6.5절). 프로젝트의 기준선 목록(작업 행은 빼고). `bl_no` 순.

    부르는 쪽: 06 S-Curve. 입력: `pjt_seq`.
    출력(list[dict]): `bl_seq`, `bl_no`, `bl_name`(`초기계획`·`변경계획n`), `bl_kind_cd`, `bl_kind`, `saved_at`, `saved_by`(user_seq),
    `saved_by_name`, `reason_cd`, `reason_text`, `catchup_seq`(03 Catch-Up 번호).
    """
    rows = s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq).order_by(WbBaseline.bl_no)).all()
    names = _user_names(s, (b.saved_by for b in rows))
    return [{"bl_seq": b.bl_seq, "bl_no": b.bl_no, "bl_name": b.bl_name, "bl_kind_cd": b.bl_kind_cd, "bl_kind": _name(b.bl_kind_cd, s),
             "saved_at": b.saved_at, "saved_by": b.saved_by, "saved_by_name": names.get(b.saved_by), "reason_cd": b.reason_cd,
             "reason_text": b.reason_text, "catchup_seq": b.catchup_seq} for b in rows]


def open_plan_draft(s: Session, *, pjt_seq: int, catchup_seq: int, rows: list[dict], requester_user_seq: int) -> dict:
    """02 9.2절 `open_plan_draft` (7.13·7.18절). 승인된 Catch-Up Plan의 새 계획 날짜를 02-06 편집 상태로 연다(저장하지 않는다).

    부르는 쪽: 03 Catch-Up Plan [계획 변경안 열기].
    입력: `pjt_seq`, `catchup_seq`, `rows` = `[{"task_key", "plan_from", "plan_to"}, …]`(새 계획시작·완료), `requester_user_seq`.
    하는 일: 요청자가 `can(…, WB_EDIT)`이고 편집 잠금이 비었거나 자기 것이면 잠금을 잡고 `pj_project.pending_catchup_seq`를 적는다.
    받은 값은 계획 칸에만 들어간다(실적·예상은 건드리지 않음). 없는 작업이거나 완료된 작업의 행은 넣지 않고 경고로 돌려준다.
    출력(dict): `ok`(bool), `url`(성공이면 `"/projects/{pjt_seq}/tasks?catchup={catchup_seq}"`, 아니면 None),
    `error`(실패일 때 `"locked"` / `"forbidden"` / `"pending_other"`, 성공이면 None. 본문을 채우기 전에는 `"not_implemented"`),
    `locked_by`(`locked`일 때 잠금을 쥔 `user_seq`), `locked_since`(그 시작 시각), `warnings`(list, 넣지 못한 행 `{"task_key", "reason"}`).
    """
    from . import draft

    return draft.open_plan_draft(s, pjt_seq=pjt_seq, catchup_seq=catchup_seq, rows=rows, requester_user_seq=requester_user_seq)


# ---------------------------------------------------------------- 승인자·접근


def _is_gate_task(s: Session, task_seq: int) -> bool:
    """04 `gate_of_task(s, task_seq=…)`가 `{"is_gate_task": bool, "gate": …}`를 돌려준다(04 독스트링). 04가 아직 없으면 게이트 아님으로 본다
    (게이트 작업의 `approver_user_seq`는 늘 비어 있으므로 결과는 같다)."""
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return False
    res = gr.gate_of_task(s, task_seq=task_seq)
    return bool(res.get("is_gate_task")) if isinstance(res, dict) else bool(res)


def resolve_approver(s: Session, *, task_key: str) -> dict:
    """02 9.2절 `resolve_approver`. 작업의 승인자를 찾는다. 지정 승인자(`wb_task.approver_user_seq`), 없으면 그 프로젝트 PM.

    부르는 쪽: 03 승인 요청, 01 알림 수신자. 입력: `task_key`.
    출력(dict): `user_seq`(int 또는 None. 게이트 작업이거나 PM도 없으면 None), `gate`(bool, 게이트 작업이면 True — 승인 요청 대상이 아님),
    `source`(`"지정"` / `"PM"` / None). 없는 작업은 `NotFound`.
    """
    t = s.scalars(select(WbTask).where(WbTask.task_key == task_key)).first()
    if t is None:
        raise NotFound("작업을 찾을 수 없습니다.")
    if _is_gate_task(s, t.task_seq):
        return {"user_seq": None, "gate": True, "source": None}
    if t.approver_user_seq:
        return {"user_seq": t.approver_user_seq, "gate": False, "source": "지정"}
    pm = s.scalar(select(PjProject.pm_user_seq).where(PjProject.pjt_seq == t.pjt_seq))
    return {"user_seq": pm, "gate": False, "source": "PM" if pm else None}


def check_project_access(s: Session, *, user_seq: int, pjt_seq: int, action: str = "조회") -> dict:
    """02 9.2절 `check_project_access` (8.2절, 조정 결정 D17). 이 문서의 화면 API가 부르는 입구. 01 `project_access`와 `can`을 불러 그대로
    돌려준다. 판정 규칙을 따로 갖지 않는다(다른 문서는 01을 직접 부른다).

    입력: `user_seq`, `pjt_seq`, `action`(`"조회"` 또는 01 8.3절 동작 코드. 예 `WB_EDIT`).
    출력(dict): `allowed`(bool), `reason`(거절 사유 글 또는 None). 01의 `project_access`·`can`이 만들어지기 전에는 늘 거부다.
    """
    from . import views

    return views.check_project_access(s, user_seq=user_seq, pjt_seq=pjt_seq, action=action)


# ---------------------------------------------------------------- 목록 조회


def _status_at(s: Session, pjt_seq: int, at: datetime) -> str | None:
    """`pj_status_hist`로 본 `at` 시점의 판정 상태 코드(6.2절: `changed_at ≤ at < ended_at`). 이력이 없으면 None."""
    return s.scalar(select(PjStatusHist.to_status_cd).where(
        PjStatusHist.pjt_seq == pjt_seq, PjStatusHist.changed_at <= at,
        or_(PjStatusHist.ended_at.is_(None), PjStatusHist.ended_at > at)).order_by(PjStatusHist.changed_at.desc()))


def list_projects(s: Session, *, base_date: date | None = None, biz_unit_cd: str | None = None, dept_seq: int | None = None,
                  status: str | None = None, user: int | None = None) -> list[dict]:
    """02 9.2절 `list_projects`. 프로젝트 머리 목록. `pjt_seq` 순.

    부르는 쪽: 06 일별 집계·모든 목록 화면.
    입력(모두 선택): `base_date`(기준일, 기본 오늘. 오늘보다 앞이면 판정 상태를 `pj_status_hist`로 그날 값으로 바꿔 준다. 이력이 없으면 지금 값),
    `biz_unit_cd`(ERP 사업단위 코드), `dept_seq`(책임부서, 하위 부서는 포함하지 않는다), `status`(판정 상태 이름 또는 코드. 기준일 상태로 거른다),
    `user`(조회자 `user_seq`. 주면 01 `visible_projects`로 거른다).
    출력(list[dict]): `pjt_seq`, `pjt_guid`, `erp_pjt_no`(번호), `pjt_name`, `kind_cd`·`kind`(구분), `type_seq`, `type_name`(유형), `cust_cd`,
    `cust_name`(매출처), `biz_unit_cd`(사업부), `resp_dept_seq`, `resp_dept_cd`(책임부서), `pm_user_seq`, `pm_name`, `pmo_user_seq`, `pmo_name`,
    `mgmt_status_cd`·`mgmt_status`(관리 상태), `status_cd`·`status`(판정 상태), `current_stage_task_seq`, `current_stage`(현재 STAGE 이름),
    `plan_from`·`plan_to`(계획기간: PROJECT 행, 없으면 ERP 계획기간), `fc_finish`(예상 완료일), `program_seq`, `program_name`,
    `sec_grade_cd`·`sec_grade`(등급).
    """
    today = clock.today()
    at = datetime.combine(base_date, time.max) if base_date and base_date < today else None
    q = select(PjProject).order_by(PjProject.pjt_seq)
    if biz_unit_cd:
        q = q.where(PjProject.biz_unit_cd == biz_unit_cd)
    if dept_seq:
        q = q.where(PjProject.resp_dept_seq == dept_seq)
    if user is not None:  # 01 7.2절: 조회자가 볼 수 있는 프로젝트만(`visible_projects`)
        from ..sy.access import visible_projects

        q = q.where(PjProject.pjt_seq.in_(visible_projects(s, user)))
    projects = s.scalars(q).all()
    want = None
    if status:
        want = status if len(status) == 7 and status.startswith("2001") else code("2001", status, session=s)
    types = {t.type_seq: t.type_name for t in s.scalars(select(PjType))}
    programs = {p.program_seq: p.program_name for p in s.scalars(select(PjProgram))}
    users = _user_names(s, [u for p in projects for u in (p.pm_user_seq, p.pmo_user_seq)])
    roots = {t.pjt_seq: t for t in s.scalars(select(WbTask).where(WbTask.parent_seq.is_(None)))}
    stage_ids = [p.current_stage_task_seq for p in projects if p.current_stage_task_seq]
    stage_names = {}
    if stage_ids:
        stage_names = {r[0]: r[1] for r in s.execute(select(WbTask.task_seq, WbStage.stage_name).join(
            WbStage, WbStage.stage_seq == WbTask.stage_seq).where(WbTask.task_seq.in_(stage_ids)))}
    out = []
    for p in projects:
        st = (_status_at(s, p.pjt_seq, at) if at else None) or p.status_cd
        if want and st != want:
            continue
        root = roots.get(p.pjt_seq)
        out.append({
            "pjt_seq": p.pjt_seq, "pjt_guid": p.pjt_guid, "erp_pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "kind_cd": p.kind_cd,
            "kind": _name(p.kind_cd, s), "type_seq": p.type_seq, "type_name": types.get(p.type_seq), "cust_cd": p.cust_cd,
            "cust_name": p.cust_name, "biz_unit_cd": p.biz_unit_cd, "resp_dept_seq": p.resp_dept_seq, "resp_dept_cd": p.resp_dept_cd,
            "pm_user_seq": p.pm_user_seq, "pm_name": users.get(p.pm_user_seq), "pmo_user_seq": p.pmo_user_seq,
            "pmo_name": users.get(p.pmo_user_seq), "mgmt_status_cd": p.mgmt_status_cd, "mgmt_status": _name(p.mgmt_status_cd, s),
            "status_cd": st, "status": _name(st, s), "current_stage_task_seq": p.current_stage_task_seq,
            "current_stage": stage_names.get(p.current_stage_task_seq),
            "plan_from": (root.plan_from if root and root.plan_from else p.erp_plan_from),
            "plan_to": (root.plan_to if root and root.plan_to else p.erp_plan_to), "fc_finish": p.fc_finish,
            "program_seq": p.program_seq, "program_name": programs.get(p.program_seq), "sec_grade_cd": p.sec_grade_cd,
            "sec_grade": _name(p.sec_grade_cd, s)})
    return out


def list_assignments(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, dept_seq: int | None = None,
                     date_from: date | None = None, date_to: date | None = None) -> list[dict]:
    """02 9.2절 `list_assignments` (6.4절 `wb_task_assign`). 작업 × 사람 × 단위% 목록.

    부르는 쪽: 06-02 구역 E, 06-08, 06-10, 06-11.
    입력(모두 선택, 주면 모두 만족): `pjt_seq`, `user_seq`(그 사람의 배정), `dept_seq`(그 부서에 지금 속한 사람 `sy_user.dept_seq`의 배정),
    `date_from`·`date_to`(계획 기간이 이 기간과 겹치는 작업만. 한쪽만 줘도 된다).
    출력(list[dict], 프로젝트·`disp_id`·대표 먼저 순): `task_seq`, `task_key`, `pjt_seq`, `disp_id`(ID), `task_name`, `unit_seq`(호기),
    `task_flag_cd`·`task_flag`(작업종류, 일반이면 None), `plan_from`, `plan_to`, `is_critical`(bool), `user_seq`, `user_name`,
    `unit_pct`(int), `is_main`(bool, 대표).
    """
    q = (select(WbTaskAssign, WbTask, SyUser).join(WbTask, WbTask.task_seq == WbTaskAssign.task_seq)
         .join(SyUser, SyUser.user_seq == WbTaskAssign.user_seq))
    if pjt_seq:
        q = q.where(WbTask.pjt_seq == pjt_seq)
    if user_seq:
        q = q.where(WbTaskAssign.user_seq == user_seq)
    if dept_seq:
        q = q.where(SyUser.dept_seq == dept_seq)
    if date_from:
        q = q.where(or_(WbTask.plan_to.is_(None), WbTask.plan_to >= date_from))
    if date_to:
        q = q.where(or_(WbTask.plan_from.is_(None), WbTask.plan_from <= date_to))
    q = q.order_by(WbTask.pjt_seq, WbTask.disp_id, WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq)
    return [{"task_seq": t.task_seq, "task_key": t.task_key, "pjt_seq": t.pjt_seq, "disp_id": t.disp_id, "task_name": t.task_name,
             "unit_seq": t.unit_seq, "task_flag_cd": t.task_flag_cd, "task_flag": _name(t.task_flag_cd, s), "plan_from": t.plan_from,
             "plan_to": t.plan_to, "is_critical": bool(t.is_critical), "user_seq": a.user_seq, "user_name": u.user_name,
             "unit_pct": a.unit_pct, "is_main": bool(a.is_main)} for a, t, u in s.execute(q)]


def plan_mh(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, date_from: date | None = None,
            date_to: date | None = None, daily: bool = False) -> dict:
    """02 9.2절 `plan_mh` (7.17절). 계획공수(MH).

    부르는 쪽: 06 구역 K·06-11·06-14.
    입력: `pjt_seq` 또는 `user_seq`(둘 중 하나 이상), `date_from`·`date_to`(기간. 주면 그 기간 안의 평일만 센다), `daily`(날짜별 값을 함께 달라).
    계산: 배정 단위% ÷ 100 × `PJ_MH_PER_DAY` × 기간 안 평일(월~금) 수. 공휴일은 빼지 않는다(1차).
    출력(dict): `total_mh`(float, 합), `daily`(`daily=True`일 때만 `{"YYYY-MM-DD": float, …}`, 아니면 None).
    """
    from . import views

    return views.plan_mh(s, pjt_seq=pjt_seq, user_seq=user_seq, date_from=date_from, date_to=date_to, daily=daily)


# ---------------------------------------------------------------- 화면 부품 (02-03 구역 2·3, 06-02 구역 A·B)


def stage_cards(s: Session, *, pjt_seq: int, stage_seq: int | None = None) -> dict:
    """02 9.2절 화면 부품 `stage_cards` (02-03 구역 2, 7.11절). 프로젝트에서 쓰는 STAGE마다 카드 하나.

    부르는 쪽: 06-02 구역 A(02-03도 같은 부품). 입력: `pjt_seq`, `stage_seq`(선택. 주면 그 STAGE 카드만).
    출력(dict): `current_stage_task_seq`(int 또는 None, 현재 STAGE 행), `cards`(list, STAGE 순서대로) 항목:
    `stage_seq`, `stage_order`(n), `stage_name`, `task_seq`(STAGE 행), `done_rate`(float, STAGE 진도율), `is_current`(bool, `진행중` 배지),
    `phase`(`"완료"` / `"진행"` / `"예정"`), `done_date`(실적완료, 끝난 STAGE), `plan_to`(계획일, 진행 중 STAGE), `fc_to`(예상일),
    `late_days`(int, 예상일이 계획일보다 늦으면 늦은 일수, 아니면 None. 화면이 빨갛게 보임), `gate_code`, `gate_name`,
    `gate_status`(04 `gate_of_task`의 게이트 상태 이름. 04 값 그대로, 없으면 None).
    """
    from . import views

    return views.stage_cards(s, pjt_seq=pjt_seq, stage_seq=stage_seq)


def key_task_table(s: Session, *, pjt_seq: int, stage_seq: int | None = None) -> dict:
    """02 9.2절 화면 부품 `key_task_table` (02-03 구역 3). `(단계명) STAGE 주요, KEY TASK 현황` 표.

    부르는 쪽: 06-02 구역 B. 입력: `pjt_seq`, `stage_seq`(선택, 기본은 현재 STAGE).
    출력(dict): `stage_seq`, `stage_name`(고른 STAGE), `rows`(list, 그 STAGE 아래 작업종류가 주요·Key인 말단 작업, `disp_id` 순) 항목:
    `task_seq`, `task_key`, `task_name`, `status_cd`·`status`(03이 판정한 작업 상태), `task_flag_cd`·`task_flag`(유형), `assignee`(담당자 이름 글),
    `plan_from`, `plan_to`, `plan_days`, `act_from`, `act_to`, `act_days`(int, 실적완료 − 실적시작 + 1, 완료 전이면 오늘까지), `done_rate`(float),
    `is_gate`(bool, 게이트 작업).
    """
    from . import views

    return views.key_task_table(s, pjt_seq=pjt_seq, stage_seq=stage_seq)


# ---------------------------------------------------------------- 2차


@pending(default=lambda: {"ok": False, "error": "not_implemented", "url": None, "locked_by": None, "locked_since": None, "warnings": []})
def insert_tasks(s: Session, *, pjt_seq: int, parent_task_key: str, rows: list[dict], requester_user_seq: int) -> dict:
    """02 9.2절 `insert_tasks` (**2차**, 05-12 모듈 일괄 생성이 부른다). 서명만 둔다.

    입력: `pjt_seq`, `parent_task_key`(상위 작업 키), `rows`(템플릿 행 또는 `{"task_name", "task_type", "plan_days", "unit_seq"}`), `requester_user_seq`.
    하는 일: 편집 잠금을 잡고 행을 편집 내용으로 넣는다. 저장은 PM이 02-06에서 한다(`open_plan_draft`와 같은 방식).
    출력(dict): `open_plan_draft`와 같은 모양(`ok`, `url`, `error`, `locked_by`, `locked_since`, `warnings`).
    """


# ---------------------------------------------------------------- 화면이 부르는 처리 (02 12.1절)

from .baseline import build_wbs_payload, check_baseline, delete_baseline, save_baseline, update_baseline_description  # noqa: E402,F401
from .draft import cancel_plan_draft  # noqa: E402,F401
from .edit import check_delete, save_tasks  # noqa: E402,F401
from .lock import acquire_lock, force_release, heartbeat, lock_status, release_lock, release_on_close  # noqa: E402,F401
from .snapshot import compare_baselines, compare_snapshots, list_snapshots, make_snapshot  # noqa: E402,F401
from .template import create_wbs_from_template, preview_template  # noqa: E402,F401
from .wbs import get_wbs  # noqa: E402,F401
