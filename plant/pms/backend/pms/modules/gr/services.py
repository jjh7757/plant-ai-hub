"""04 게이트와 품질이 다른 문서에 제공하는 처리 (설계서 04 9.2절). 다른 문서는 이 파일의 함수를 부른다.

모두 PMS 안의 함수 호출이다(같은 DB, 부른 쪽 트랜잭션 안. 커밋하지 않는다). 첫 인자는 SQLAlchemy 세션 `s`, 나머지는 이름 있는 인자다.
코드 칸(구분·심각도·원천 등)은 코드값(`4012001`), 이름(`일정 지연`), 약어(`WK_DELAY`, `H`) 어느 것으로 넘겨도 된다.

| 처리 | 부르는 쪽 | 본문 |
|---|---|---|
| `issue_create`, `issue_update`, `issue_close`, `issue_reopen` | 03, 05, 04 안 | 있음(`issue.py`) |
| `issue_summary` | 06, 02 | 있음 |
| `deliv_required_check`, `deliv_evaluate` | 03, 02 | 있음(`deliv.py`) |
| `gate_sync`, `gate_summary` | 02, 06 | 있음(`gate.py`, `gate_view.py`) |
| `gate_of_task`, `gate_open_list`, `ref_count_by_task` | 02, 03, 05 | 있음 |
| `risk_summary` | 06 | 있음 |
| `file_put`, `file_list`, `file_get`, `file_remove` | 02, 03, 05, 04 안 | 있음(7.13절) |
| `comment_list` / `comment_add` | 02, 03, 04 안 | 있음 / 있음(`comment.py`) |

2차인 `deliv_rate`는 만들지 않았다. 이 파일에는 `@pending`이 남은 처리가 없다. 산출물 검색(`@search_provider`)·내려받기 기록 정리(`purge`)는 `deliv.py`·`deliv_search.py`가
등록하고, 04-18 부품은 `screens/s0418.py`다.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import Date, Integer, String, and_, column, func, inspect, select, table
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from pms import config as pms_config

from ..sy.models import SyCode, SyUser
from ..sy.services import code, code_name, config, config_list, dept_of, grade_level
from . import comment as _comment
from . import issue as _issue
from .models import (
    DvComment, DvDoc, DvDownloadLog, DvFile, DvFileVer, DvKind, DvAcl, GrCheck, GrCondition, GrGate, IsIssue, RkRisk,
)

__all__ = [
    "issue_create", "issue_update", "issue_close", "issue_reopen", "issue_summary", "deliv_required_check",
    "deliv_evaluate", "gate_sync", "gate_of_task", "gate_open_list", "gate_summary", "ref_count_by_task", "risk_summary",
    "file_put", "file_list", "file_get", "file_remove", "comment_add", "comment_list",
]

# 다른 모듈(02·05)의 표는 모델을 가져오지 않고 이름과 필요한 칸만 적은 가벼운 표 정의로 읽는다(읽기 전용).
_WB_TASK = table("wb_task", column("task_seq", Integer), column("pjt_seq", Integer), column("stage_seq", Integer),
                 column("plan_to", Date))
_PJ_PROJECT = table("pj_project", column("pjt_seq", Integer), column("pjt_name", String), column("pm_user_seq", Integer))


# ---------------------------------------------------------------- 공통 도우미


def _has_table(s: Session, name: str) -> bool:
    return inspect(s.connection()).has_table(name)


def _cd(s: Session, major: str, value: str | None) -> str | None:
    """코드값·이름·약어(`ext_cd`) 어느 것이든 코드값으로. 없으면 `Invalid`."""
    if value is None or value == "":
        return None
    v = str(value).strip()
    if len(v) == 7 and v.isdigit():
        return v
    row = s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == major, (SyCode.code_name == v) | (SyCode.ext_cd == v))).first()
    if row is None:
        raise Invalid(f"코드 {major}에 '{v}' 값이 없습니다.")
    return row


def _plan_to(s: Session, task_seqs: list[int]) -> dict[int, date | None]:
    """02 `wb_task.plan_to`(계획완료일). 02 표가 없으면 빈 딕셔너리."""
    ids = [t for t in set(task_seqs) if t is not None]
    if not ids or not _has_table(s, "wb_task"):
        return {}
    rows = s.execute(select(_WB_TASK.c.task_seq, _WB_TASK.c.plan_to).where(_WB_TASK.c.task_seq.in_(ids))).all()
    return {r[0]: r[1] for r in rows}


def _pjt_names(s: Session, pjt_seqs: list[int]) -> dict[int, str]:
    ids = [p for p in set(pjt_seqs) if p is not None]
    if not ids or not _has_table(s, "pj_project"):
        return {}
    rows = s.execute(select(_PJ_PROJECT.c.pjt_seq, _PJ_PROJECT.c.pjt_name).where(_PJ_PROJECT.c.pjt_seq.in_(ids))).all()
    return {r[0]: r[1] for r in rows}


def _code_names(s: Session, major: str) -> list[tuple[str, str]]:
    return [(r.code_cd, r.code_name) for r in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.sort_no, SyCode.code_cd))]


def _clear_status_cds(s: Session) -> list[str]:
    """GR 블로커 해소 상태(설정 `is.blocker_clear_status`, 이름 목록) → 코드값."""
    names = config_list("is.blocker_clear_status", ["종료", "취소"], session=s)
    return [code("4011", n, session=s) for n in names]


def _issue_label(issue_no: int) -> str:
    return f"I-{issue_no:03d}"


def _risk_label(risk_no: int) -> str:
    return f"R-{risk_no:03d}"


# ---------------------------------------------------------------- 이슈 (7.7절)


def issue_create(s: Session, *, pjt_seq: int, title: str, type_cd: str, severity_cd: str | None = None, content: str | None = None,
                 task_seq: int | None = None, task_key: str | None = None, unit_seq: int | None = None,
                 raised_by: int | None = None, action_user_seq: int | None = None, want_date: date | None = None,
                 src_cd: str = "MANUAL", src_key: str | None = None, delay_days: int | None = None,
                 is_gr_blocker: bool | None = None, blocker_gate_seq: int | None = None, sec_grade: str | None = None,
                 data_origin: str | None = None, merge_key: str | None = None) -> dict:
    """이슈 생성 처리 (04 9.2절·7.7절). 부르는 쪽: 03(작업 지연), 05(NCR), 04 안(게이트 지연·조건 기한경과·리스크 전환·직접 등록).

    입력(모두 이름 있는 인자): `pjt_seq`, 작업(`task_seq` 또는 `task_key`, 선택), 호기 `unit_seq`(선택, 작업이 있으면 작업의 호기),
    구분 `type_cd`(4012), 심각도 `severity_cd`(4013, 비우면 M), `title`(앞의 `[구분]`은 뗀다), `content`,
    제기자 `raised_by`(비우거나 `SYSTEM`의 user_seq면 시스템), 조치자 `action_user_seq`(비우면 작업 대표 담당자 → PM),
    조치희망일 `want_date`(비우면 설정 `is.want_days`), **원천 종류 `src_cd`(4014 코드·약어)와 원천 키 `src_key`**, `delay_days`,
    GR 블로커 `is_gr_blocker`와 대상 `blocker_gate_seq`(비우면 7.5절 규칙), `sec_grade`·`data_origin`(비우면 프로젝트), `merge_key`(선택,
    원천이 NCR이면 비워도 `NCR:(부적합번호)`로 채운다).
    같은 (프로젝트, 원천 종류, 원천 키)의 `is_src_open = 1` 이슈가 있으면 새로 만들지 않고 지연일수·심각도(올리기만)·내용 끝 한 줄을 갱신한다.

    출력: `{"issue_seq": int, "issue_no": int, "created": 1|0(0 = 같은 원천의 열린 이슈를 갱신), "warnings": [str, …]}`
    (경고: 대상 게이트를 정하지 못해 블로커를 켜지 못함 등).
    """
    return _issue.create(s, pjt_seq=pjt_seq, title=title, type_cd=type_cd, severity_cd=severity_cd, content=content, task_seq=task_seq,
                         task_key=task_key, unit_seq=unit_seq, raised_by=raised_by, action_user_seq=action_user_seq, want_date=want_date,
                         src_cd=src_cd, src_key=src_key, delay_days=delay_days, is_gr_blocker=is_gr_blocker,
                         blocker_gate_seq=blocker_gate_seq, sec_grade=sec_grade, data_origin=data_origin, merge_key=merge_key)


def issue_update(s: Session, *, src_cd: str | None = None, src_key: str | None = None, issue_seq: int | None = None,
                 changes: dict[str, Any] | None = None, acted_by: int | None = None) -> dict:
    """이슈 고치기 처리 (04 9.2절·7.7절). 부르는 쪽: 05(처리유형 변경·작업 수동 연결), 04 안.

    입력: 원천 `src_cd` + `src_key`(같은 원천의 가장 최근 이슈) 또는 `issue_seq`, 바꿀 칸 `changes`(키: `title`, `content`, `severity_cd`,
    `task_seq`, `unit_seq`, `is_gr_blocker`, `action_user_seq`, `want_date`, `delay_days` 중 넘어온 것만), 처리자 `acted_by`(비우면 시스템).
    작업이 바뀌면 호기와 GR 블로커 대상 게이트를 다시 정한다. 이력 `SRC_UPDATE`.

    출력: `{"issue_seq": int|None, "changed": [바뀐 칸 이름, …], "closed": bool}` — 종료·취소된 이슈면 고치지 않고 `closed = True`.
    """
    return _issue.update(s, src_cd=src_cd, src_key=src_key, issue_seq=issue_seq, changes=changes, acted_by=acted_by)


def issue_close(s: Session, *, src_cd: str | None = None, src_key: str | None = None, issue_seq: int | None = None,
                reason: str = "", acted_by: int | None = None) -> list[dict]:
    """이슈 종료 처리 (04 9.2절·7.7절). 부르는 쪽: 03(작업 100% 승인), 05(NCR 종결), 04 안(게이트 판정·조건 확인·무효).

    입력: 원천 `src_cd` + `src_key`(`is_src_open = 1`인 이슈) 또는 `issue_seq`, 종료 사유 `reason`, 처리자 `acted_by`(비우면 시스템).
    `is_src_open = 0`으로 두고 상태가 오픈·진행일 때만 `종료`로 바꾼다(이력 `AUTO_CLOSE`). 조치완료·홀드는 `SRC_CLEAR`만 남긴다.

    출력: 처리한 이슈마다 `{"issue_seq": int, "result": "종료함" | "원천 해소만" | "이미 닫힘"}`의 목록. 대상이 없으면 빈 목록.
    (03 문서는 "종료한 issue_seq 목록"이라 적었다 — 종료함인 것만 고르려면 `result == "종료함"`.)
    """
    return _issue.close(s, src_cd=src_cd, src_key=src_key, issue_seq=issue_seq, reason=reason, acted_by=acted_by)


def issue_reopen(s: Session, *, src_cd: str, src_key: str, reason: str = "", acted_by: int | None = None) -> dict:
    """이슈 다시 열기 처리 (04 9.2절·7.7절). 부르는 쪽: 05(종결된 NCR이 다시 미결로 올 때).

    같은 원천의 가장 최근 이슈를 `is_src_open = 1`로 두고 상태가 종료이면 `오픈`으로 되돌린다(이력 `SRC_REOPEN`). 취소된 이슈면 다시 열지
    않고 새 이슈를 만든다.

    출력: `{"issue_seq": int|None, "reopened": bool(다시 열었음), "created_new": bool(취소된 이슈여서 새로 만들었음)}`.
    """
    return _issue.reopen(s, src_cd=src_cd, src_key=src_key, reason=reason, acted_by=acted_by)


def issue_summary(s: Session, *, pjt_seq: int | None = None, pjt_seqs: list[int] | None = None, as_of: date | None = None) -> dict:
    """이슈 집계 (04 9.2절). 부르는 쪽: 06(프로젝트 대시보드 이슈 현황, 미결 이슈·긴급, 프로젝트 비교, 경보 6001005, 일별 집계),
    02(IF-PMS-03 경고 `ISSUE_OPEN`, 요약정보 `이슈 현황` 도넛).

    입력: 범위 — 프로젝트 하나 `pjt_seq` 또는 프로젝트 목록 `pjt_seqs`(06이 `visible_projects()`로 거른 것. 둘 다 비면 전체), 기준일 `as_of`
    (비우면 오늘. 기준일 뒤에 제기된 이슈는 세지 않는다). 미결 = 오픈·진행·조치완료·홀드(종료·취소 아님).

    출력 딕셔너리:
    - `as_of`: date, `total`: 이슈 수, `open_count`: 미결 수, `urgent_open_count`: 긴급(H) 미결 수
    - `by_status`, `by_type`, `by_severity`: `[{"code_cd", "name", "count"}, …]` (코드 순서. 상태·심각도는 0건도 넣고, 구분은 쓰인 것과 기본 값 모두)
    - `open_by_action_dept`: `[{"dept_seq": int|None, "open_count": int, "urgent_count": int}, …]` — 조치자 부서별 미결
      (`action_dept_seq`, 비어 있으면 조치자의 그날 `dept_of`, 그것도 없으면 `dept_seq = None`)
    - `gr_blocker_count`: 미해소 GR 블로커 수(설정 `is.blocker_clear_status`에 들지 않은 이슈)
    - `gr_blockers`: `[{"issue_seq", "issue_no", "issue_label"("I-001"), "title", "pjt_seq", "pjt_name", "gate_seq", "gate_code", "gate_plan_to"}, …]`
      (`gate_plan_to`는 02 `wb_task.plan_to`, 02 표가 없으면 None)
    """
    day = as_of or clock.today()
    q = select(IsIssue)
    if pjt_seq is not None:
        q = q.where(IsIssue.pjt_seq == pjt_seq)
    elif pjt_seqs is not None:
        q = q.where(IsIssue.pjt_seq.in_(list(pjt_seqs)))
    q = q.where(IsIssue.raised_on <= day)
    rows = list(s.scalars(q))

    statuses = _code_names(s, "4011")
    closed_cds = {code("4011", "종료", session=s), code("4011", "취소", session=s)}
    urgent = code("4013", "긴급", session=s)
    clear = set(_clear_status_cds(s))
    is_open = [r for r in rows if r.status_cd not in closed_cds]

    def counted(major: str, attr: str, only_used: bool) -> list[dict]:
        cnt = Counter(getattr(r, attr) for r in rows)
        out = []
        for cd, name in _code_names(s, major):
            if only_used and cd not in cnt:
                continue
            out.append({"code_cd": cd, "name": name, "count": cnt.get(cd, 0)})
        return out

    by_dept: dict[int | None, dict] = {}
    for r in is_open:
        dept = r.action_dept_seq
        if dept is None and r.action_user_seq is not None:
            dept = dept_of(r.action_user_seq, day, session=s)
        d = by_dept.setdefault(dept, {"dept_seq": dept, "open_count": 0, "urgent_count": 0})
        d["open_count"] += 1
        if r.severity_cd == urgent:
            d["urgent_count"] += 1

    blockers = [r for r in rows if r.is_gr_blocker and r.status_cd not in clear and r.blocker_gate_seq is not None]
    gates = {g.gate_seq: g for g in s.scalars(select(GrGate).where(GrGate.gate_seq.in_({r.blocker_gate_seq for r in blockers})))} if blockers else {}
    plan = _plan_to(s, [g.gate_task_seq for g in gates.values()])
    names = _pjt_names(s, [r.pjt_seq for r in blockers])
    gr_blockers = []
    for r in sorted(blockers, key=lambda x: (x.pjt_seq, x.issue_no)):
        g = gates.get(r.blocker_gate_seq)
        gr_blockers.append({
            "issue_seq": r.issue_seq, "issue_no": r.issue_no, "issue_label": _issue_label(r.issue_no), "title": r.title,
            "pjt_seq": r.pjt_seq, "pjt_name": names.get(r.pjt_seq), "gate_seq": r.blocker_gate_seq,
            "gate_code": g.gate_code if g else None, "gate_plan_to": plan.get(g.gate_task_seq) if g else None,
        })
    return {
        "as_of": day, "total": len(rows), "open_count": len(is_open),
        "urgent_open_count": sum(1 for r in is_open if r.severity_cd == urgent),
        "by_status": [{"code_cd": cd, "name": name, "count": sum(1 for r in rows if r.status_cd == cd)} for cd, name in statuses],
        "by_type": counted("4012", "type_cd", False),
        "by_severity": counted("4013", "severity_cd", False),
        "open_by_action_dept": sorted(by_dept.values(), key=lambda d: (d["dept_seq"] is None, d["dept_seq"] or 0)),
        "gr_blocker_count": len(gr_blockers), "gr_blockers": gr_blockers,
    }


# ---------------------------------------------------------------- 산출물 (7.9절)


def deliv_required_check(s: Session, *, task_seqs: list[int]) -> dict[int, dict]:
    """필수 산출물 충족 조회 (04 9.2절·7.9절). 부르는 쪽: 03(승인 요청·승인 검사, 내 작업·작업 승인 화면의 산출물 열),
    02(02-07 작업 목록의 `산출물` O/X), 04 안(게이트 점검).

    입력: `task_seqs`(02 `wb_task.task_seq` 목록).

    출력: `{task_seq: {...}}`. 작업마다 —
    - `is_required`: 필수 대상 여부(작업종류 `주요`·`Key`)
    - `kind_seq`, `kind_name`: 지정 산출물 종류(02 `wb_task.deliv_kind_seq`, 없으면 `kind_seq = None`, `kind_name = "미지정"`)
    - `registered`: 등록됨(지정 종류가 있으면 그 종류의 지우지 않은 글에 지우지 않은 파일 1개 이상. 미지정이면 종류 불문)
    - `doc_count`: 산출물 글 수(지우지 않은 것), `latest_doc_seq`, `latest_ver`("v3", 없으면 None)
    - `eval`: 평가 대표값 — 필수 산출물 글들의 평가 중 가장 나쁜 값(부적합 > 보완필요 > 미평가 > 적합) 이름. 미등록이면 `파일없음`,
      평가 대상이 아닌 종류면 `—`
    결과에 없는 `task_seq`(02에 없는 작업)는 필수 대상이 아닌 것으로 본다. 02에 있는 작업은 필수 대상이 아니어도 한 줄을 돌려준다(`is_required = False`).
    본문은 `deliv.py`(`required_check`).
    """
    from . import deliv as _deliv

    return _deliv.required_check(s, task_seqs=task_seqs)


def deliv_evaluate(s: Session, *, doc_seq: int, eval_cd: str, evaluator_user_seq: int, opinion: str | None = None) -> dict:
    """산출물 평가 처리 (04 9.2절·4.5절). 부르는 쪽: 03(작업 승인 화면에서 평가).

    입력: `doc_seq`, 평가 `eval_cd`(4031 코드·이름), 의견 `opinion`, 평가자 `evaluator_user_seq`.
    평가 대상이 아닌 종류면 거부(`Invalid`). `보완필요`·`부적합`이면 등록자에게 알림 `DV-02`.

    평가자는 PM, PMO, 점검자, 그 작업의 승인자다(아니면 `Forbidden`). 평가는 `적합`·`보완필요`·`부적합` 중에서 고른다. 본문은 `deliv.py`(`evaluate`).

    출력: `{"doc_seq": int, "eval_cd": str, "saved": bool, "notified": int}`(`notified`는 더한 키 — DV-02를 넣은 사람 수).
    """
    from . import deliv as _deliv

    return _deliv.evaluate(s, doc_seq=doc_seq, eval_cd=eval_cd, evaluator_user_seq=evaluator_user_seq, opinion=opinion)


# ---------------------------------------------------------------- 게이트 (7.1·7.11절)


def gate_sync(s: Session, *, pjt_seq: int) -> dict:
    """게이트 맞추기 처리 (04 9.2절·7.1절). 부르는 쪽: 02(WBS 저장, 초기·변경계획 저장, 템플릿 적용).

    입력: `pjt_seq`. 프로젝트의 STAGE 행마다 게이트가 없으면 만들고(점검 기준을 `gr_check` 차수 0으로 복사), 게이트 작업(STAGE 아래 작업종류
    `Key` 중 계획완료일이 가장 늦은 것)이 바뀌면 `gate_task_seq`를 고치고, 끝나지 않은 게이트의 대기·진행을 다시 정하고, WBS에서 사라진
    STAGE의 게이트(차수 0)는 `is_void = 1`로 둔다.

    출력: `{"created": int, "updated": int, "voided": int,
    "status_changed": [{"gate_seq", "gate_code", "from_status_cd", "to_status_cd"}, …], "warnings": [str, …]}`
    (경고: `STAGE (이름)에 게이트 작업(Key)이 없습니다`. 저장은 막지 않는다). 본문은 `gate.py`.
    """
    from . import gate as _gate

    return _gate.sync(s, pjt_seq=pjt_seq)


def _gate_dict(g: GrGate, status_names: dict[str, str], plan_to: date | None, blocker_count: int) -> dict:
    return {
        "gate_seq": g.gate_seq, "pjt_seq": g.pjt_seq, "gate_no": g.gate_no, "gate_code": g.gate_code, "gate_name": g.gate_name,
        "status_cd": g.status_cd, "status_name": status_names.get(g.status_cd), "in_review": bool(g.in_review),
        "cur_review_no": g.cur_review_no, "decided_on": g.decided_on, "plan_to": plan_to, "stage_seq": g.stage_seq,
        "stage_task_seq": g.stage_task_seq, "gate_task_seq": g.gate_task_seq, "blocker_count": blocker_count,
    }


def _blocker_counts(s: Session, gate_seqs: list[int]) -> dict[int, int]:
    if not gate_seqs:
        return {}
    clear = _clear_status_cds(s)
    rows = s.execute(
        select(IsIssue.blocker_gate_seq, func.count()).where(
            IsIssue.blocker_gate_seq.in_(gate_seqs), IsIssue.is_gr_blocker == True,  # noqa: E712
            IsIssue.status_cd.not_in(clear)).group_by(IsIssue.blocker_gate_seq)).all()
    return {r[0]: r[1] for r in rows}


def gate_of_task(s: Session, *, task_seq: int | None = None, pjt_seq: int | None = None) -> dict:
    """게이트 조회 (04 9.2절). 부르는 쪽: 02(요약정보 현재 STAGE, STAGE 카드, 게이트 띠), 03(게이트 작업 여부 표시), 05(STAGE의 게이트 상태).

    입력: `task_seq` 또는 `pjt_seq` 중 하나. 무효(`is_void`) 게이트는 뺀다.

    출력 — 작업이면 `{"task_seq": int, "is_gate_task": bool, "gate": 게이트 | None}`(`gate`는 그 작업이 속한 STAGE의 게이트. 작업이 STAGE 행이거나
    02 `wb_task.stage_seq`로 STAGE를 알 수 있을 때. 게이트가 없으면 None). 프로젝트면 `{"pjt_seq": int, "gates": [게이트, …]}`(`gate_no` 순서).
    게이트 딕셔너리: `gate_seq`, `pjt_seq`, `gate_no`, `gate_code`, `gate_name`, `status_cd`, `status_name`, `in_review`(심사중), `cur_review_no`(차수),
    `decided_on`(판정일), `plan_to`(게이트 작업의 계획완료일 = 계획일, 02 표가 없으면 None), `stage_seq`, `stage_task_seq`(STAGE 행 task_seq),
    `gate_task_seq`, `blocker_count`(미해소 GR 블로커 수).
    """
    if (task_seq is None) == (pjt_seq is None):
        raise ValueError("task_seq와 pjt_seq 중 정확히 하나를 넘겨야 합니다.")
    status_names = {cd: nm for cd, nm in _code_names(s, "4001")}
    live = GrGate.is_void == False  # noqa: E712

    def build(gates: list[GrGate]) -> list[dict]:
        plan = _plan_to(s, [g.gate_task_seq for g in gates])
        cnt = _blocker_counts(s, [g.gate_seq for g in gates])
        return [_gate_dict(g, status_names, plan.get(g.gate_task_seq), cnt.get(g.gate_seq, 0)) for g in gates]

    if pjt_seq is not None:
        gates = list(s.scalars(select(GrGate).where(GrGate.pjt_seq == pjt_seq, live).order_by(GrGate.gate_no, GrGate.gate_seq)))
        return {"pjt_seq": pjt_seq, "gates": build(gates)}

    own = s.scalars(select(GrGate).where(GrGate.gate_task_seq == task_seq, live)).first()
    if own is not None:
        return {"task_seq": task_seq, "is_gate_task": True, "gate": build([own])[0]}
    gate = s.scalars(select(GrGate).where(GrGate.stage_task_seq == task_seq, live)).first()
    if gate is None and _has_table(s, "wb_task"):
        row = s.execute(select(_WB_TASK.c.pjt_seq, _WB_TASK.c.stage_seq).where(_WB_TASK.c.task_seq == task_seq)).first()
        if row is not None and row[1] is not None:
            gate = s.scalars(select(GrGate).where(GrGate.pjt_seq == row[0], GrGate.stage_seq == row[1], live)).first()
    return {"task_seq": task_seq, "is_gate_task": False, "gate": build([gate])[0] if gate is not None else None}


def gate_open_list(s: Session, *, pjt_seq: int) -> dict:
    """열린 게이트 조회 (04 9.2절·7.11절). 부르는 쪽: 02(IF-PMS-03 완료 요청, 02 문서의 "미결 게이트 조회").

    열린 게이트 = 무효가 아닌 게이트 중 상태가 대기·진행·반려인 것, 또는 조건부통과이면서 `확인`이 아닌 조건이 있는 것.

    출력: `{"pjt_seq": int, "count": int, "gates": [{"gate_seq", "gate_code", "gate_name", "status_cd", "status_name", "unconfirmed_cond_count"}, …],
    "reason": str}` — `reason`은 02가 HTTP 409 `GATE_OPEN`에 붙이는 거부 사유 문장
    (예 `열린 게이트 4건: GR3 조달 점검(진행), GR4 제작 점검(대기)`). 열린 게이트가 없으면 `count = 0`, `reason = ""`.
    """
    status_names = {cd: nm for cd, nm in _code_names(s, "4001")}
    cond_ok = code("4006", "확인", session=s)
    pass_cond = code("4001", "조건부통과", session=s)
    ended = {code("4001", n, session=s) for n in ("통과", "조건부통과", "스킵")}
    gates = list(s.scalars(select(GrGate).where(GrGate.pjt_seq == pjt_seq, GrGate.is_void == False)  # noqa: E712
                           .order_by(GrGate.gate_no, GrGate.gate_seq)))
    unconf = {}
    if gates:
        rows = s.execute(select(GrCondition.gate_seq, func.count()).where(
            GrCondition.gate_seq.in_([g.gate_seq for g in gates]), GrCondition.status_cd != cond_ok).group_by(GrCondition.gate_seq)).all()
        unconf = {r[0]: r[1] for r in rows}
    out = []
    for g in gates:
        n = unconf.get(g.gate_seq, 0)
        if g.status_cd not in ended or (g.status_cd == pass_cond and n > 0):
            out.append({"gate_seq": g.gate_seq, "gate_code": g.gate_code, "gate_name": g.gate_name, "status_cd": g.status_cd,
                        "status_name": status_names.get(g.status_cd), "unconfirmed_cond_count": n})
    reason = ""
    if out:
        parts = [f"{o['gate_code']} {o['gate_name']}({o['status_name']}" + (f", 미확인 조건 {o['unconfirmed_cond_count']}건" if o["unconfirmed_cond_count"] else "") + ")"
                 for o in out]
        reason = f"열린 게이트 {len(out)}건: " + ", ".join(parts)
    return {"pjt_seq": pjt_seq, "count": len(out), "gates": out, "reason": reason}


def gate_summary(s: Session, *, as_of: date | None = None, pjt_seqs: list[int] | None = None,
                 period_from: date | None = None, period_to: date | None = None) -> dict:
    """게이트 현황 집계 (04 9.2절). 부르는 쪽: 06(종합 대시보드 `게이트 리뷰 현황`, 제조용 `GR 단계별 현황`·`GR Pass / Fail`, 프로젝트 목록의 GR 단계, 일별 집계).

    입력: 기준일 `as_of`(비우면 오늘), 범위 `pjt_seqs`(06이 `visible_projects()`로 거른 프로젝트 목록), 통과·반려 수를 셀 기간
    `period_from`~`period_to`(비우면 올해).

    출력: `{"status_counts": [{"code_cd", "name", "count"}, …](대기·진행·심사중·통과·조건부통과·반려·스킵), "delay_count": int,
    "due_soon_or_delayed": [{"gate_seq", "gate_label"(게이트 명), "pjt_seq", "pjt_name", "status_name", "plan_to", "delay_days"}, …](`심사 임박 · 지연`),
    "current_gates": [{"pjt_seq", "gate_code", "gate_name", "status_cd"}, …](프로젝트별 현재 게이트),
    "passed_count": int, "rejected_count": int(기간 안), "check_counts": {"pass", "partial", "fail", "none"}(점검 결과 건수)}`.
    `심사중`은 진행의 일부라 `status_counts`의 `진행`에도 들어 있다(`code_cd`는 None). `passed_count`는 통과 + 조건부통과 판정 차수 수. 본문은 `gate_view.py`.
    """
    from . import gate_view

    return gate_view.summary(s, as_of=as_of, pjt_seqs=pjt_seqs, period_from=period_from, period_to=period_to)


def ref_count_by_task(s: Session, *, task_seqs: list[int]) -> dict[int, dict]:
    """걸린 건수 조회 (04 9.2절·개요 6.1절). 부르는 쪽: 02(작업·STAGE 삭제 전, 02-07 `연결` 칸).

    입력: `task_seqs`(02 `wb_task.task_seq` 목록).

    출력: `{task_seq: {"issue_count", "risk_count", "doc_count", "check_count", "gate_count", "total"}}` — 입력한 작업 모두가 키로 들어 있다.
    `issue_count` 이슈 수, `risk_count` 리스크(식별 작업) 수, `doc_count` 지우지 않은 산출물 글 수, `check_count` 게이트 점검 항목 수(차수 1 이상),
    `gate_count` 차수 1 이상인 게이트(그 작업이 게이트 작업이거나 STAGE 행) 수, `total` 위 다섯의 합. 하나라도 있으면 02는 지우지 않는다.
    """
    ids = list(dict.fromkeys(task_seqs))
    out = {t: {"issue_count": 0, "risk_count": 0, "doc_count": 0, "check_count": 0, "gate_count": 0, "total": 0} for t in ids}
    if not ids:
        return out

    def fill(key: str, task_col, *where):
        rows = s.execute(select(task_col, func.count()).where(task_col.in_(ids), *where).group_by(task_col)).all()
        for t, n in rows:
            out[t][key] += n

    fill("issue_count", IsIssue.task_seq)
    fill("risk_count", RkRisk.task_seq)
    fill("doc_count", DvDoc.task_seq, DvDoc.is_deleted == False)  # noqa: E712
    fill("check_count", GrCheck.task_seq, GrCheck.review_no >= 1)
    for col in (GrGate.gate_task_seq, GrGate.stage_task_seq):
        fill("gate_count", col, GrGate.cur_review_no >= 1, GrGate.is_void == False)  # noqa: E712
    for v in out.values():
        v["total"] = v["issue_count"] + v["risk_count"] + v["doc_count"] + v["check_count"] + v["gate_count"]
    return out


# ---------------------------------------------------------------- 리스크 (7.6절)


def risk_summary(s: Session, *, pjt_seqs: list[int] | None = None, shared_only: bool = False) -> dict:
    """리스크 집계 (04 9.2절·7.6절). 부르는 쪽: 06(종합 대시보드 `전사 리스크`, 일별 집계).

    입력: 범위 — `shared_only`(전사 공유만) 또는 프로젝트 목록 `pjt_seqs`(06이 `visible_projects()`로 거른 것. 둘 다 비면 전체).

    출력: `{"matrix": [{"prob": 1~3, "impact": 1~3, "count": int}, …](9칸. 해결을 뺀 관리·이슈를 센다),
    "attention_count": 주의 필요(상태 관리이고 위험도가 설정 `rk.attention_score` 이상),
    "managing_count": 관리중(상태 관리), "resolved_count": 해결, "to_issue_count": 이슈 전환,
    "attention_list": [{"risk_seq", "risk_no", "risk_label"("R-001"), "title", "score", "due_date", "pjt_seq", "pjt_name"}, …](위험도 큰 순)}`.
    """
    q = select(RkRisk)
    if shared_only:
        q = q.where(RkRisk.is_shared == True)  # noqa: E712
    if pjt_seqs is not None:
        q = q.where(RkRisk.pjt_seq.in_(list(pjt_seqs)))
    rows = list(s.scalars(q))
    manage, to_issue, resolved = (code("4024", n, session=s) for n in ("관리", "이슈", "해결"))
    limit = config("rk.attention_score", 6, session=s)
    live = [r for r in rows if r.status_cd != resolved]
    cell = Counter((r.prob, r.impact) for r in live)
    attention = sorted((r for r in rows if r.status_cd == manage and r.score >= limit), key=lambda r: (-r.score, r.pjt_seq, r.risk_no))
    names = _pjt_names(s, [r.pjt_seq for r in attention])
    return {
        "matrix": [{"prob": p, "impact": i, "count": cell.get((p, i), 0)} for p in (1, 2, 3) for i in (1, 2, 3)],
        "attention_count": len(attention),
        "managing_count": sum(1 for r in rows if r.status_cd == manage),
        "resolved_count": sum(1 for r in rows if r.status_cd == resolved),
        "to_issue_count": sum(1 for r in rows if r.status_cd == to_issue),
        "attention_list": [{"risk_seq": r.risk_seq, "risk_no": r.risk_no, "risk_label": _risk_label(r.risk_no), "title": r.title,
                            "score": r.score, "due_date": r.due_date, "pjt_seq": r.pjt_seq, "pjt_name": names.get(r.pjt_seq)}
                           for r in attention],
    }


# ---------------------------------------------------------------- 댓글


def comment_add(s: Session, *, owner_kind: str, owner_key: str, pjt_seq: int | None, body: str, user_seq: int | None = None) -> dict:
    """댓글 처리 — 쓰기 (04 9.2절). 부르는 쪽: 02·03(작업 댓글, 주인 종류 `TASK`), 04 안(`DVDOC` 산출물, `ISSUE` 이슈).

    입력: 주인 종류 `owner_kind`(`DVDOC`·`ISSUE`·`TASK`), 주인 키 `owner_key`, `pjt_seq`, 본문 `body`(4000자 안), 작성자 `user_seq`.
    산출물 댓글이면 등록자에게 알림 `DV-01`(산출물 에이전트가 `comment.add` 안에 붙인다).

    출력: `{"comment_seq": int}`.
    """
    return _comment.add(s, owner_kind=owner_kind, owner_key=owner_key, pjt_seq=pjt_seq, body=body, user_seq=user_seq)


def comment_list(s: Session, *, owner_kind: str, owner_key: str) -> list[dict]:
    """댓글 처리 — 목록 (04 9.2절). 부르는 쪽: 02·03(작업 댓글 아이콘 건수), 04 안.

    입력: 주인 종류 `owner_kind`, 주인 키 `owner_key`. 지운 댓글은 뺀다.

    출력: 오래된 순 `[{"comment_seq", "body", "user_seq"(작성자), "user_name", "created_at"}, …]`. 건수는 `len(...)`.
    """
    rows = s.execute(
        select(DvComment, SyUser.user_name).outerjoin(SyUser, SyUser.user_seq == DvComment.created_by)
        .where(DvComment.owner_kind == owner_kind, DvComment.owner_key == str(owner_key), DvComment.is_deleted == False)  # noqa: E712
        .order_by(DvComment.comment_seq)).all()
    return [{"comment_seq": c.comment_seq, "body": c.body, "user_seq": c.created_by, "user_name": name, "created_at": c.created_at}
            for c, name in rows]


# ---------------------------------------------------------------- 첨부 저장소 (7.13절)

# 확장자 목록과 관계없이 거절하는 실행 파일 확장자(7.13절)
EXECUTABLE_EXT = {"exe", "bat", "cmd", "com", "ps1", "psm1", "js", "jse", "vbs", "vbe", "wsf", "msi", "scr", "jar", "dll",
                  "sh", "lnk", "reg", "hta", "cpl"}
OWNER_DOC = "산출물"  # 4032. 버전이 쌓이는 주인은 산출물뿐이다(개요 5.6절)


def store_root(s: Session) -> Path:
    """첨부 저장 위치: 설정 `dv.store_root`, 비어 있으면 `pms.config.DATA_DIR / "files"`."""
    v = config("dv.store_root", None, session=s)
    return Path(v) if v else Path(pms_config.DATA_DIR) / "files"


def _ext(file_name: str) -> str:
    return os.path.splitext(file_name)[1].lstrip(".").lower()


def _recount_doc(s: Session, doc_seq: int, *, touched: bool = False) -> None:
    """산출물 글의 지우지 않은 파일 수(`file_cnt`)를 다시 센다. 파일·버전을 올렸으면 `last_ver_at`도 갱신한다."""
    doc = s.get(DvDoc, doc_seq)
    if doc is None:
        return
    doc.file_cnt = s.scalar(select(func.count()).select_from(DvFile).where(
        DvFile.owner_kind_cd == code("4032", OWNER_DOC, session=s), DvFile.owner_key == str(doc_seq), DvFile.is_deleted == False)) or 0  # noqa: E712
    if touched:
        doc.last_ver_at = clock.now()
    s.flush()


def file_put(s: Session, *, owner_kind: str, owner_key: str | int, file_name: str, data: bytes, pjt_seq: int | None = None,
             user_seq: int | None = None, sec_grade: str | None = None, data_origin: str | None = None,
             content_type: str | None = None, ver_memo: str | None = None, file_seq: int | None = None,
             restored_from_ver: int | None = None, allow_doc: bool = True) -> dict:
    """첨부 올리기 (04 9.2절·7.13절). 부르는 쪽: 02(프로젝트 기본정보 첨부·가이드 문서), 03(승인 요청 첨부), 05(NCR 첨부), 04 안(산출물·이슈·게이트).

    입력: 주인 종류 `owner_kind`(4032 이름·코드: `산출물`, `이슈`, `승인 요청` 등), 주인 키 `owner_key`, `file_name`(올린 이름), `data`(파일 바이트),
    `pjt_seq`(권한 검사용, 가이드 문서만 비움), 올린 사람 `user_seq`(비우면 시스템), 등급 `sec_grade`(1008, 비우면 산출물은 글의 등급, 나머지는 `사내`),
    출처 `data_origin`(1009, 비우면 글의 출처 또는 `자사`), `content_type`, `ver_memo`.
    `file_seq`를 주면 그 파일의 **새 버전**을 올린다(산출물만. 심사중인 게이트의 심사 보고서에는 올릴 수 없고, 등급은 낮출 수 없다).
    `restored_from_ver`는 복원으로 만든 버전의 원 버전 번호다.
    `allow_doc`: 거짓이면 주인 종류가 `산출물`인 호출을 `Invalid`로 막는다. 산출물 파일은 04 산출물 처리(`deliv.add_file`)만 올리므로, 화면이
    (이슈·NCR·리스크·점검 항목처럼) 자기 주인 종류의 파일만 올리는 자리에서는 `allow_doc=False`로 불러 키 번호가 우연히 겹치는 남의 산출물 글에
    파일이 붙는 길을 막는다. 02·03이 부르는 서명은 그대로다(권한 점검 1).

    검사(어기면 `Invalid`): 실행 파일(`exe`, `bat`, `ps1`, `js` 등)은 거절, 확장자는 산출물 종류의 허용 확장자 또는 설정 `dv.allow_ext`,
    크기는 설정 `dv.file_max_mb`. 출처가 `라이선서 제공`이면 등급을 `통제기술` 아래로 둘 수 없다(7.10절).
    파일 본문은 저장 위치 아래 `연/월/file_ver_seq`에 두고 SHA-256을 계산해 `dv_file_ver`에 적는다. 산출물이면 글의 `file_cnt`·`last_ver_at`을 고치고,
    새 버전이면 평가를 `미평가`로 되돌린다.

    출력: `{"file_seq": int, "file_ver_seq": int, "ver_no": int, "file_name": str, "size_bytes": int, "sha256": str, "sec_grade_cd": str}`.
    """
    kind_cd = _cd(s, "4032", owner_kind)
    key = str(owner_key)
    name = os.path.basename((file_name or "").replace("\\", "/")).strip()
    if not name:
        raise Invalid("파일 이름이 없습니다.")
    ext = _ext(name)
    if ext in EXECUTABLE_EXT:
        raise Invalid(f"실행 파일(.{ext})은 올릴 수 없습니다.")
    is_doc = kind_cd == code("4032", OWNER_DOC, session=s)
    if is_doc and not allow_doc:
        raise Invalid("산출물 파일은 산출물 화면에서만 올릴 수 있습니다.")

    doc = None
    allow = config_list("dv.allow_ext", [], session=s)
    if is_doc:
        doc = s.get(DvDoc, int(key)) if key.isdigit() else None
        if doc is None:
            raise NotFound("산출물 글을 찾을 수 없습니다.")
        kind = s.get(DvKind, doc.kind_seq)
        if kind is not None and kind.allow_ext:
            allow = [x.strip().lower().lstrip(".") for x in kind.allow_ext.split(",") if x.strip()]
        pjt_seq = pjt_seq if pjt_seq is not None else doc.pjt_seq
    if ext not in [a.lower() for a in allow]:
        raise Invalid(f"허용하지 않는 확장자입니다(.{ext}). 올릴 수 있는 파일: {', '.join(allow)}")
    max_mb = config("dv.file_max_mb", 200, session=s)
    if len(data) > max_mb * 1024 * 1024:
        raise Invalid(f"파일이 너무 큽니다. 한 파일은 {max_mb}MB까지 올릴 수 있습니다.")

    # 등급·출처 (7.10절): 낮출 수 없고, 라이선서 제공은 통제기술 아래로 둘 수 없다
    grade_cd = _cd(s, "1008", sec_grade) or (doc.sec_grade if doc else code("1008", "사내", session=s))
    origin_cd = _cd(s, "1009", data_origin) or (doc.data_origin if doc else code("1009", "자사", session=s))
    existing = None
    if file_seq is not None:
        existing = s.get(DvFile, file_seq)
        if existing is None or existing.is_deleted:
            raise NotFound("파일을 찾을 수 없습니다.")
        if not is_doc or existing.owner_kind_cd != kind_cd or existing.owner_key != key:
            raise Invalid("새 버전은 같은 산출물 글의 파일에만 올릴 수 있습니다.")
        if grade_level(existing.sec_grade, session=s) > grade_level(grade_cd, session=s):
            grade_cd = existing.sec_grade
    if origin_cd == code("1009", "라이선서 제공", session=s) and grade_level(grade_cd, session=s) < 4:
        grade_cd = code("1008", "통제기술", session=s)
    if is_doc and doc.gate_seq is not None:  # 게이트 심사 보고서는 심사중에 잠긴다(4.5절)
        gate = s.get(GrGate, doc.gate_seq)
        if gate is not None and gate.in_review:
            raise Invalid("심사 중에는 심사 보고서를 올릴 수 없습니다.")

    now = clock.now()
    if existing is None:
        f = DvFile(owner_kind_cd=kind_cd, owner_key=key, pjt_seq=pjt_seq, file_name=name, cur_ver_no=1, sec_grade=grade_cd,
                   data_origin=origin_cd, is_deleted=False)
        s.add(f)
        s.flush()
        ver_no = 1
    else:
        f = existing
        ver_no = f.cur_ver_no + 1
        f.cur_ver_no = ver_no
        f.file_name = name
        f.sec_grade, f.data_origin = grade_cd, origin_cd
    v = DvFileVer(file_seq=f.file_seq, ver_no=ver_no, size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                  content_type=content_type, ver_memo=ver_memo, restored_from_ver=restored_from_ver, uploaded_by=user_seq,
                  uploaded_at=now, act_dept_seq=dept_of(user_seq, now.date(), session=s) if user_seq else None)
    s.add(v)
    s.flush()
    v.store_key = f"{now.year}/{now.month:02d}/{v.file_ver_seq}"  # 원래 파일명을 경로에 쓰지 않는다
    path = store_root(s) / v.store_key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if is_doc:
        if existing is not None and doc.eval_cd is not None:
            doc.eval_cd = code("4031", "미평가", session=s)  # 새 버전을 올리면 평가는 `미평가`로 돌아간다(4.5절)
            doc.eval_opinion = doc.eval_by = doc.eval_at = None
        _recount_doc(s, doc.doc_seq, touched=True)
    s.flush()
    return {"file_seq": f.file_seq, "file_ver_seq": v.file_ver_seq, "ver_no": ver_no, "file_name": name, "size_bytes": v.size_bytes,
            "sha256": v.sha256, "sec_grade_cd": f.sec_grade}


def file_list(s: Session, *, owner_kind: str, owner_key: str | int, include_deleted: bool = False) -> list[dict]:
    """첨부 목록 (04 9.2절·7.13절). 부르는 쪽: 02(프로젝트 첨부 표), 03(승인 요청 첨부), 05(NCR 첨부 탭), 04 안.

    입력: 주인 종류 `owner_kind`(4032), 주인 키 `owner_key`, `include_deleted`(기본은 지운 파일을 뺀다).

    출력: 올린 순서 `[{"file_seq", "file_name", "ver_no"(현재 버전), "file_ver_seq"(현재 버전의 키), "size_bytes", "sha256", "uploaded_by", "uploaded_by_name",
    "uploaded_at", "sec_grade_cd", "sec_grade"(이름), "data_origin_cd", "is_deleted"}, …]` — 등록자·등록일·크기는 현재 버전의 값이다.
    """
    kind_cd = _cd(s, "4032", owner_kind)
    q = (select(DvFile, DvFileVer, SyUser.user_name)
         .join(DvFileVer, and_(DvFileVer.file_seq == DvFile.file_seq, DvFileVer.ver_no == DvFile.cur_ver_no))
         .outerjoin(SyUser, SyUser.user_seq == DvFileVer.uploaded_by)
         .where(DvFile.owner_kind_cd == kind_cd, DvFile.owner_key == str(owner_key)).order_by(DvFile.file_seq))
    if not include_deleted:
        q = q.where(DvFile.is_deleted == False)  # noqa: E712
    return [{"file_seq": f.file_seq, "file_name": f.file_name, "ver_no": f.cur_ver_no, "file_ver_seq": v.file_ver_seq,
             "size_bytes": v.size_bytes, "sha256": v.sha256, "uploaded_by": v.uploaded_by, "uploaded_by_name": uname,
             "uploaded_at": v.uploaded_at, "sec_grade_cd": f.sec_grade, "sec_grade": code_name(f.sec_grade),
             "data_origin_cd": f.data_origin, "is_deleted": bool(f.is_deleted)}
            for f, v, uname in s.execute(q).all()]


def _can_open(s: Session, user_seq: int, pjt_seq: int | None) -> bool:
    """01 `can(s, user_seq, pjt_seq, "DV_OPEN")`(8.2절). 산출물 파일에만 건다. 프로젝트가 없으면(가이드 문서) 참."""
    from ..sy.access import can

    if pjt_seq is None:
        return True
    return bool(can(s, user_seq, pjt_seq, "DV_OPEN"))


def _is_pm(s: Session, user_seq: int, pjt_seq: int | None) -> bool:
    if pjt_seq is None or not _has_table(s, "pj_project"):
        return False
    try:
        return s.scalar(select(_PJ_PROJECT.c.pm_user_seq).where(_PJ_PROJECT.c.pjt_seq == pjt_seq)) == user_seq
    except DBAPIError:
        return False


def file_get(s: Session, *, file_seq: int, user_seq: int | None = None, ver_no: int | None = None, via: str = "SINGLE",
             reason: str | None = None, client_ip: str | None = None) -> dict:
    """첨부 내려받기 (04 9.2절·7.13절). 부르는 쪽: 02·03·05·04 안(화면의 내려받기).

    입력: `file_seq`, 받는 사람 `user_seq`(비우면 시스템 호출이라 권한 검사를 하지 않는다), `ver_no`(비우면 현재 버전), `via`(`SINGLE`·`BULK`·`PREVIEW`),
    `reason`(대외비 이상 일괄 다운로드 사유), `client_ip`.

    차례: 지운 파일은 `NotFound` → 권한 검사(`user_seq`가 있을 때. 01 `can(…, DV_OPEN)`이 있으면 그것, 통제기술 산출물은 열람 지정자·등록자·PM만, 아니면
    `Forbidden`) → 저장된 SHA-256 대조(틀리면 보내지 않고 `Conflict`, 코드 `integrity_failed`) → 기록(`dv_download_log`: 산출물은 늘, 그 밖의 첨부는 등급이
    대외비 이상일 때만) → 반환.

    출력: `{"file_seq", "file_ver_seq", "ver_no", "file_name", "content_type", "size_bytes", "sha256", "sec_grade_cd", "data"(bytes)}`.
    """
    f = s.get(DvFile, file_seq)
    if f is None or f.is_deleted:
        raise NotFound("파일을 찾을 수 없습니다.")
    ver = s.scalars(select(DvFileVer).where(DvFileVer.file_seq == file_seq, DvFileVer.ver_no == (ver_no or f.cur_ver_no))).first()
    if ver is None:
        raise NotFound("파일 버전을 찾을 수 없습니다.")
    is_doc = f.owner_kind_cd == code("4032", OWNER_DOC, session=s)
    level = grade_level(f.sec_grade, session=s)
    if user_seq is not None and is_doc:  # 산출물 파일만 01 `DV_OPEN`과 행 조건을 건다. 이슈 등 다른 첨부는 부르는 화면이 판정한다(8.2절)
        doc = s.get(DvDoc, int(f.owner_key))
        if f.pjt_seq is not None and not _can_open(s, user_seq, f.pjt_seq):
            raise Forbidden("이 파일을 열 권한이 없습니다.")
        if level >= 4:  # 통제기술: 열람 지정자, 등록자, PM만(8.2절)
            allowed = (s.get(DvAcl, (int(f.owner_key), user_seq)) is not None or (doc is not None and doc.created_by == user_seq)
                       or _is_pm(s, user_seq, f.pjt_seq))
            if not allowed:
                raise Forbidden("통제기술 산출물은 열람이 지정된 사람만 열 수 있습니다.")
        if doc is not None:  # 협력업체는 자기 담당 작업만, 대외비 이상은 열람(`PREVIEW`)만
            from . import deliv as _deliv

            _deliv.check_file_open(s, user_seq, doc, via=via)
    path = store_root(s) / (ver.store_key or "")
    if not ver.store_key or not path.is_file():
        raise NotFound("저장소에서 파일 본문을 찾을 수 없습니다.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ver.sha256:
        raise Conflict("저장된 파일이 올릴 때와 다릅니다(SHA-256 불일치). 파일을 보내지 않았습니다.", code="integrity_failed")
    if is_doc or level >= 3:
        s.add(DvDownloadLog(file_ver_seq=ver.file_ver_seq, pjt_seq=f.pjt_seq, user_seq=user_seq, down_at=clock.now(), via=via,
                            reason=reason, client_ip=client_ip, sec_grade=f.sec_grade))
        s.flush()
    return {"file_seq": f.file_seq, "file_ver_seq": ver.file_ver_seq, "ver_no": ver.ver_no, "file_name": f.file_name,
            "content_type": ver.content_type, "size_bytes": ver.size_bytes, "sha256": ver.sha256, "sec_grade_cd": f.sec_grade, "data": data}


def file_remove(s: Session, *, file_seq: int, user_seq: int | None = None) -> dict:
    """첨부 지우기 (04 9.2절·7.13절). 부르는 쪽: 02·03·05·04 안.

    `is_deleted`만 켠다. 저장소의 본문과 `dv_file_ver`는 남긴다(1차는 실제로 지우지 않는다). 산출물이면 글의 `file_cnt`를 다시 센다.
    누가 지울 수 있는지(등록자·PM, 실적이 승인된 작업의 글은 지울 수 없음 등)는 부르는 화면이 판정한다.

    출력: `{"file_seq": int, "removed": bool(이번에 지웠음), "already_deleted": bool}`. 없는 파일은 `NotFound`.
    """
    f = s.get(DvFile, file_seq)
    if f is None:
        raise NotFound("파일을 찾을 수 없습니다.")
    if f.is_deleted:
        return {"file_seq": file_seq, "removed": False, "already_deleted": True}
    f.is_deleted = True
    s.flush()
    if f.owner_kind_cd == code("4032", OWNER_DOC, session=s) and f.owner_key.isdigit():
        _recount_doc(s, int(f.owner_key))
    return {"file_seq": file_seq, "removed": True, "already_deleted": False}
