"""ERP 연동 수신 처리: IF-PMS-02 프로젝트 생성, IF-PMS-03 프로젝트 변경·종료 (PMS 02 9.1절, 연동 계약 4.2·5.2절).

`interfaces/projects.py`의 `@if_endpoint` 함수가 서명·되풀이 거르기·`if_log`를 한 뒤 이 파일의 `receive_project`·`receive_event`를 부른다.
처리는 부른 쪽 트랜잭션 안에서 돌고 커밋하지 않는다. 업무 거절은 예외로 던진다(응답 상태와 본문 모양은 아래).

## ERP가 보내는 본문 (`erp/modules/pj/project_services.py`의 `build_create_payload`·`build_event_payload`)

- IF-PMS-02: `pjt_no`, `rev`, `pjt_name`, `type{type_seq, type_name}`, `sales_basis{code, name}`, `cust{cust_cd, cust_name}`, `dom_exp{code, name}`,
  `plan_from`·`plan_to`·`contract_from`·`contract_to`(ISO 날짜 글), `resp_dept_cd`, `resp_emp_no`, `pm_emp_no`, `deliv_items[]`, `units[]`,
  `sec_grade`·`data_origin`(정수), `changed_at`. 계약 금액은 오지 않는다.
- IF-PMS-03: `pjt_no`, `rev`, `state{code, name}`(확정·완료·중단), `state_seq`, `rev_reason`, `changed_items[]`(바뀐 키 이름),
  `sec_grade`, `data_origin`, `changed_at`와, 차수 변경이면 바뀐 항목 자체(`plan_from`…`contract_to`, `pm_emp_no`, `deliv_items`, `units`).
  `확정` 상태는 세 뜻이다: 차수 변경(관리 상태 진행), 완료취소(관리 상태 종료), 중단취소(관리 상태 홀드). PMS가 지금 관리 상태로 가른다.

## 응답

- 성공 200. 경고(`TASK_OPEN`·`ISSUE_OPEN`, 책임자 못 찾음 등)는 `warnings[]`와, 완료 경고는 `errors[]`에 `{code, count, message, level: "warn"}`로도 싣는다
  (ERP `_split_errors`가 `level == "warn"`을 경고로 읽는다).
- 422 `user_not_found`: PM 사번을 01에서 못 찾았다. 본문 `code`가 `user_not_found`이고 ERP가 그것을 읽어 사용자 동기화 뒤 다시 보낸다.
- 409 `completion_rejected`: 완료 점검 거부. 본문 `code`는 첫 사유 코드, `reasons[]`가 `{code, count, message}` 전부, `message`는 사유 글을 이은 문장이다.
  (공용 `@if_endpoint`가 업무 거절 응답의 `errors`를 `[message]`로 덮어 쓰므로 구조화한 사유는 `reasons`에 둔다. 연동 요청 문서 참고.)
- 거부는 `pj_erp_event`와 히스토리 `연동`에 남아야 하는데, 거부하면 이 트랜잭션이 되돌려지므로 **따로 연 세션으로 먼저 커밋**해 남긴다
  (`_record_rejection`. 거부를 판단하기 전에는 아무것도 쓰지 않으므로 바깥 트랜잭션과 겹치지 않는다).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import AppError, Conflict, FieldError, Invalid
from plant_common.integration.inbound import accept_seq, hold_inbound
from plant_common.integration.outbox import release_hold
from plant_common.system import cfg

from ..sy.models import SyBizUnit, SyDept
from ..sy.services import config, group_members, grade_level, nt_put, system_user, user_by_emp_no
from . import team as tm
from .common import cd, children_map, days_inclusive, fmt, is_done, is_work_leaf, load_tasks, name_of, type_cds
from .history import History
from .models import PjErpEvent, PjProject, PjType, WbTask

CHANGE_LABELS = {"plan_from": "계획기간", "plan_to": "계획기간", "contract_from": "계약기간", "contract_to": "계약기간",
                 "pm_emp_no": "PM", "deliv_items": "납품예정일", "units": "호기"}


# ---------------------------------------------------------------- 거절 예외


class UserNotFound(AppError):
    """PM 사번을 01에서 못 찾았다(422 `user_not_found`). ERP가 사용자 동기화 뒤 다시 보낸다."""

    status = 422
    code = "user_not_found"


class CompletionRejected(Conflict):
    """완료 점검 거부(409). `reasons` = `[{code, count, message}]`."""

    code = "completion_rejected"

    def __init__(self, reasons: list[dict]):
        text = "; ".join(f"{r['message']} [{r['code']}]" for r in reasons)
        super().__init__(f"완료 요청을 거부했습니다: {text}", code=reasons[0]["code"], reasons=reasons)
        self.reasons = reasons


# ---------------------------------------------------------------- 도우미


def _sys(s: Session) -> int:
    return system_user("시스템(ERP)", session=s)


def _text(v, limit: int | None = None) -> str | None:
    t = None if v is None else str(v).strip()
    if not t:
        return None
    return t[:limit] if limit else t


def _need(body: dict, key: str, label: str) -> str:
    v = _text(body.get(key))
    if not v:
        raise Invalid(f"{label}({key})이(가) 없습니다.", [FieldError("body", None, key, f"{label}은(는) 필수입니다.")])
    return v


def _date(v, key: str) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid(f"{key} 날짜 형식이 맞지 않습니다: {v}", [FieldError("body", None, key, "날짜 형식이 맞지 않습니다.")]) from None


def _grade_cd(s: Session, major: str, value, default_name: str, key: str) -> str:
    """ERP의 정수(등급 1~4, 출처 1~3)를 코드로. 1008은 `num_val`, 1009는 소분류 순서. 코드값·이름도 받는다."""
    from ..sy.models import SyCode

    if value in (None, ""):
        return code(major, default_name, session=s)
    rows = list(s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.sort_no, SyCode.code_cd)))
    text = str(value).strip()
    for r in rows:
        if text in (r.code_cd, r.code_name):
            return r.code_cd
    if text.isdigit():
        n = int(text)
        for r in rows:
            if r.num_val == n:
                return r.code_cd
        if not any(r.num_val is not None for r in rows) and 1 <= n <= len(rows):
            return rows[n - 1].code_cd
    raise Invalid(f"{key} 값을 코드로 바꿀 수 없습니다: {value!r}", [FieldError("body", None, key, "알 수 없는 값입니다.")])


def _rank(s: Session, major: str, cd_: str | None) -> int:
    if not cd_:
        return 0
    return grade_level(cd_, session=s) if major == "1008" else int(cd_[-3:])


def _kind_name(dom_exp) -> str:
    """ERP 내외구분 → 구분(2003). 내수·국내 → 국내 수주, 그 밖 → 해외 수주(9.1절)."""
    name = dom_exp.get("name") if isinstance(dom_exp, dict) else dom_exp
    return "국내 수주" if _text(name) in (None, "내수", "국내", "국내 수주") else "해외 수주"


def _period(a, b) -> str | None:
    if a is None and b is None:
        return None
    return f"{fmt(a) or ''} ~ {fmt(b) or ''}"


def _user_label(s: Session, user_seq: int | None) -> str | None:
    if not user_seq:
        return None
    from ..sy.models import SyUser

    u = s.get(SyUser, user_seq)
    return f"{u.user_name}({u.emp_no or u.login_id})" if u else str(user_seq)


def project_by_no(s: Session, pjt_no: str) -> PjProject | None:
    return s.scalars(select(PjProject).where(PjProject.erp_pjt_no == pjt_no)).first()


def _biz_unit_cd(s: Session, body: dict, resp_dept_seq: int | None) -> str | None:
    """ERP는 사업단위를 보내지 않는다(IF-PMS-02 본문에 없음). 본문에 있으면 그것, 없으면 책임부서의 사업부 코드로 채운다."""
    given = _text(body.get("biz_unit_cd"), 20)
    if given:
        return given
    if resp_dept_seq:
        d = s.get(SyDept, resp_dept_seq)
        bu = s.get(SyBizUnit, d.biz_unit_seq) if d else None
        return bu.biz_unit_cd if bu else None
    return None


def _record_rejection(*, pjt_seq: int | None, pjt_no: str | None, if_no: str, request_id: str | None, action: str, rev: str | None,
                      state_seq: int | None, codes: list[str], text: str, changed_items: str | None = None) -> None:
    """거부를 `pj_erp_event`·히스토리 `연동`에 남긴다. 거부하면 받는 트랜잭션이 되돌려지므로 따로 연 세션에서 커밋한다.

    기록이 실패해도 거부 응답은 그대로 나간다(기록 실패가 ERP의 처리를 바꾸지 않는다)."""
    try:
        with cfg().database.session() as s2:
            s2.add(PjErpEvent(pjt_seq=pjt_seq, erp_pjt_no=pjt_no, if_no=if_no, if_request_id=request_id or None,
                              action_cd=cd(s2, "2014", action), erp_rev=_text(rev, 2), state_seq=state_seq, changed_items=changed_items,
                              result_cd=cd(s2, "2015", "거부"), reject_codes=",".join(codes)[:200], reject_text=text[:1000],
                              recv_at=clock.now()))
            if pjt_seq is not None:
                h = History(s2, pjt_seq, _sys(s2), "연동")
                h.add("연동", f"{action} 요청 거부: {','.join(codes)}"[:50], after=text[:1000])
    except Exception:  # noqa: BLE001  기록 실패는 삼킨다(거부 응답이 우선)
        pass


def _log_event(s: Session, *, pjt_seq: int | None, pjt_no: str, if_no: str, request_id: str | None, action: str, rev: str | None,
               state_seq: int | None, result: str, changed_items: str | None = None, detail: str | None = None) -> PjErpEvent:
    ev = PjErpEvent(pjt_seq=pjt_seq, erp_pjt_no=pjt_no, if_no=if_no, if_request_id=request_id or None, action_cd=cd(s, "2014", action),
                    erp_rev=_text(rev, 2), state_seq=state_seq, changed_items=changed_items, result_cd=cd(s, "2015", result),
                    recv_at=clock.now())
    s.add(ev)
    s.flush()
    return ev


# ---------------------------------------------------------------- 프로젝트유형 (02-13 규칙 4)


def resolve_type(s: Session, tp, kind_name: str) -> PjType:
    """ERP 프로젝트유형 → `pj_type`. ERP는 `type_seq`(코드 대신)와 `type_name`을 보낸다.

    ① `erp_type_cd`가 `type_seq` 글자와 같은 유형 ② 없으면 `type_name`이 같고 아직 ERP 코드가 없는 유형을 찾아 `erp_type_cd`를 채운다
    ③ 그래도 없으면 자동 생성(STAGE 체크·기본 템플릿 없음)하고 시스템 관리자에게 `PJ-TYPE-NEW`."""
    if not isinstance(tp, dict):
        raise Invalid("프로젝트유형(type)이 없습니다.", [FieldError("body", None, "type", "프로젝트유형은 필수입니다.")])
    erp_cd = _text(tp.get("type_seq") if tp.get("type_seq") is not None else tp.get("type_cd"), 20)
    name = _text(tp.get("type_name"), 100)
    if not erp_cd and not name:
        raise Invalid("프로젝트유형(type)이 없습니다.", [FieldError("body", None, "type", "프로젝트유형은 필수입니다.")])
    t = s.scalars(select(PjType).where(PjType.erp_type_cd == erp_cd)).first() if erp_cd else None
    if t is None and name:
        t = s.scalars(select(PjType).where(PjType.type_name == name, PjType.erp_type_cd.is_(None)).order_by(PjType.type_seq)).first()
        if t is not None and erp_cd:
            t.erp_type_cd = erp_cd
            s.flush()
    if t is None:
        t = PjType(erp_type_cd=erp_cd, type_name=name or erp_cd, kind_cd=cd(s, "2003", kind_name), is_auto_created=True, use_yn=True)
        s.add(t)
        s.flush()
        nt_put("PJ-TYPE-NEW", group_members("SYSADMIN", session=s), {"ref_table": "pj_type", "ref_seq": t.type_seq},
               {"type_name": t.type_name, "erp_type_cd": erp_cd or ""}, dedup_key=f"type:{t.type_seq}", session=s)
    return t


# ---------------------------------------------------------------- PM 교체 (02-05 규칙 1, 02-04 규칙 2)


def change_pm(s: Session, p: PjProject, new_user_seq: int, new_emp_no: str, h: History, by: int) -> None:
    """ERP PM 변경을 반영한다. 새 사람에게 역할 PM, 앞 PM은 PM이 빠지고 `팀원`이 붙는다. 앞 PM이 승인자인 작업은 승인자를 비운다.
    새 PM이 지금 PMO와 같으면 PMO 칸을 비우고 `PJ-PMO-CLEARED`를 넣는다."""
    old = p.pm_user_seq
    if old == new_user_seq:
        p.pm_emp_no = new_emp_no
        m = tm.ensure_member(s, p.pjt_seq, new_user_seq, "ERP")
        tm.add_role(s, m, "PM")
        return
    names = {u: _user_label(s, u) for u in (old, new_user_seq)}
    if old:
        om = tm.member_of(s, p.pjt_seq, old)
        if om is not None:
            if tm.drop_role(s, om, "PM"):
                h.add("팀 구성", "역할", before=f"{names[old]}: PM", after=f"{names[old]}: 팀원")
            tm.add_role(s, om, "팀원")
        for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.approver_user_seq == old)):
            h.add("작업", "승인자", before=names[old], after=None, task=t, label=f"{t.disp_id or ''} {t.task_name or ''}".strip())
            t.approver_user_seq = None
    nm = tm.ensure_member(s, p.pjt_seq, new_user_seq, "ERP")
    tm.add_role(s, nm, "PM")
    tm.drop_role(s, nm, "조회")  # 책임자였던 사람이 PM이 되면 PM이 우선한다(PM과 같은 사람에게는 조회를 넣지 않는다)
    h.add("팀 구성", "역할", before=None, after=f"{names[new_user_seq]}: PM")
    p.pm_user_seq, p.pm_emp_no = new_user_seq, new_emp_no
    s.flush()
    if p.pmo_user_seq == new_user_seq:  # 02-04 규칙 2
        pmo_name = _user_label(s, p.pmo_user_seq)
        tm.drop_role(s, nm, "PMO")
        p.pmo_user_seq = None
        h.add("프로젝트 정보", "PMO", before=pmo_name, after=None)
        from ..sy.models import SyUser

        nt_put("PJ-PMO-CLEARED", [new_user_seq, *group_members("PMO", session=s)],
               {"pjt_seq": p.pjt_seq, "ref_table": "pj_project", "ref_seq": p.pjt_seq},
               {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "pm_name": s.get(SyUser, new_user_seq).user_name,
                "pmo_name": s.get(SyUser, new_user_seq).user_name, "pjt_seq": p.pjt_seq},
               dedup_key=f"{p.pjt_seq}:{new_user_seq}:{clock.now():%Y%m%d%H%M%S}", session=s)


# ---------------------------------------------------------------- 05 호기·납품품목


def _save_units(s: Session, p: PjProject, body: dict, if_no: str, request_id: str | None, h: History) -> list[dict]:
    """05 `save_units`. 본문에 `units`나 `deliv_items`가 있을 때만 부른다(없는 쪽은 건드리지 않는다). 실패하면 전체 되돌림.
    돌려받은 바뀐 호기 목록을 히스토리 `프로젝트 정보`로 쓴다."""
    has_units, has_items = "units" in body, "deliv_items" in body
    if not (has_units or has_items):
        return []
    from pms.modules.mf import services as mf

    try:
        res = mf.save_units(s, pjt_seq=p.pjt_seq, rev=p.erp_rev, if_no=if_no, units=list(body.get("units") or []),
                            deliv_items=list(body.get("deliv_items") or []) if has_items else None,
                            sec_grade=body.get("sec_grade"), data_origin=body.get("data_origin"), if_request_id=request_id or None)
    except (ValueError, KeyError, TypeError) as e:
        raise Invalid(f"호기·납품품목을 반영하지 못했습니다: {e}") from e
    changes = (res or {}).get("changes") or []
    for c in changes:
        h.add("프로젝트 정보", c.get("label") or "호기", before=c.get("before"), after=c.get("after"), label=c.get("erp_unit_no"))
    return changes


# ---------------------------------------------------------------- IF-PMS-02 프로젝트 생성


def receive_project(s: Session, body, if_request_id: str | None = None) -> dict:
    """IF-PMS-02 받는 처리 (9.1절 "생성 처리" 1~6).

    같은 프로젝트번호가 이미 있으면 받은 값으로 덮어쓰고(관리 상태·WBS는 그대로) `반영`이다. PM 사번을 못 찾으면 만들지 않고 `UserNotFound`(422).
    출력: `{"processed", "skipped", "warnings", "errors", "pjt_seq", "created", "grade_cd"}`.
    """
    if not isinstance(body, dict):
        raise Invalid("본문이 JSON 객체가 아닙니다.")
    pjt_no = _need(body, "pjt_no", "프로젝트번호")
    name = _need(body, "pjt_name", "프로젝트명")[:100]
    rev = (_text(body.get("rev"), 2) or "00")
    pm_no = _text(body.get("pm_emp_no"))
    pm = user_by_emp_no(pm_no, session=s) if pm_no else None
    existing = project_by_no(s, pjt_no)
    if pm is None:  # 9.1절 2: 만들지 않고 422
        msg = f"PM 사번 {pm_no or '(없음)'}을(를) PMS에서 찾을 수 없습니다. 사용자 동기화(IF-PMS-01) 뒤 다시 보내십시오."
        _record_rejection(pjt_seq=existing.pjt_seq if existing else None, pjt_no=pjt_no, if_no="IF-PMS-02", request_id=if_request_id,
                          action="생성", rev=rev, state_seq=None, codes=["user_not_found"], text=msg)
        raise UserNotFound(msg)
    warnings: list[str] = []
    # 입력 검사는 쓰기 전에 끝낸다
    plan_from, plan_to = _date(body.get("plan_from"), "plan_from"), _date(body.get("plan_to"), "plan_to")
    contract_from, contract_to = _date(body.get("contract_from"), "contract_from"), _date(body.get("contract_to"), "contract_to")
    grade = _grade_cd(s, "1008", body.get("sec_grade"), "사내", "sec_grade")
    origin = _grade_cd(s, "1009", body.get("data_origin"), "자사", "data_origin")
    kind_name = _kind_name(body.get("dom_exp"))
    resp_no = _text(body.get("resp_emp_no"))
    resp_user = user_by_emp_no(resp_no, session=s) if resp_no else None
    if resp_no and resp_user is None:  # 책임자를 못 찾으면 비워 두고 경고만(9.1절 2)
        warnings.append(f"책임자 사번 {resp_no}을(를) PMS에서 찾지 못해 비워 두었습니다.")
    dept_cd_ = _text(body.get("resp_dept_cd"), 20)
    dept = s.scalars(select(SyDept).where(SyDept.dept_cd == dept_cd_)).first() if dept_cd_ else None
    if dept_cd_ and dept is None:
        warnings.append(f"책임부서 코드 {dept_cd_}을(를) PMS에서 찾지 못해 원문만 두었습니다.")
    cust = body.get("cust") if isinstance(body.get("cust"), dict) else {}
    ptype = resolve_type(s, body.get("type"), kind_name)
    sys_erp = _sys(s)
    created = existing is None
    if created:
        p = PjProject(pjt_guid=str(uuid.uuid4()), erp_pjt_no=pjt_no, pjt_name=name, kind_cd=cd(s, "2003", kind_name),
                      mgmt_status_cd=cd(s, "2002", "진행"), status_cd=cd(s, "2001", "시작전"), sec_grade_cd=grade, data_origin_cd=origin,
                      is_major=True, auto_schedule_yn=bool(config("PJ_AUTO_SCHEDULE_DEFAULT", True, session=s)),
                      pm_user_seq=None, erp_change_pending=False)
        s.add(p)
    else:
        p = existing
    # 값 채우기(덮어쓰기). 바뀐 칸은 before/after를 모아 히스토리로 쓴다.
    new_vals = {
        "pjt_name": name, "kind_cd": cd(s, "2003", kind_name), "type_seq": None, "cust_cd": _text(cust.get("cust_cd"), 20),
        "cust_name": _text(cust.get("cust_name"), 100), "dom_exp_cd": _text((body.get("dom_exp") or {}).get("code") if isinstance(
            body.get("dom_exp"), dict) else body.get("dom_exp"), 10), "erp_plan_from": plan_from, "erp_plan_to": plan_to,
        "contract_from": contract_from, "contract_to": contract_to, "resp_dept_cd": dept_cd_, "resp_dept_seq": dept.dept_seq if dept else None,
        "resp_emp_no": resp_no, "resp_user_seq": resp_user,
    }
    if created:
        for k, v in new_vals.items():
            setattr(p, k, v)
        p.type_seq = ptype.type_seq
        p.erp_rev = rev
        p.biz_unit_cd = _biz_unit_cd(s, body, p.resp_dept_seq)
        p.pm_emp_no, p.pm_user_seq = pm_no, pm
        s.flush()
        h = History(s, p.pjt_seq, sys_erp, "연동")
        h.add("프로젝트 정보", "프로젝트 생성", after=f"{pjt_no} 차수 {rev}")
        h.add("프로젝트 정보", "PM(ERP)", after=_user_label(s, pm))
        if resp_user:
            h.add("프로젝트 정보", "책임자", after=_user_label(s, resp_user))
        h.add("프로젝트 정보", "계획기간(ERP)", after=_period(plan_from, plan_to))
        _new_root(s, p)
        m = tm.ensure_member(s, p.pjt_seq, pm, "ERP")
        tm.add_role(s, m, "PM")
        if resp_user and resp_user != pm:  # 02-05 규칙 2: PM과 같은 사람이면 넣지 않는다
            rm = tm.ensure_member(s, p.pjt_seq, resp_user, "ERP")
            tm.add_role(s, rm, "조회")
        h.add("팀 구성", "역할", after=f"{_user_label(s, pm)}: PM")
    else:
        h = History(s, p.pjt_seq, sys_erp, "연동")
        before_type = s.get(PjType, p.type_seq).type_name if p.type_seq else None
        diffs = [("프로젝트 명", p.pjt_name, name), ("구분", name_of(s, p.kind_cd), kind_name), ("프로젝트유형", before_type, ptype.type_name),
                 ("매출처", p.cust_name, new_vals["cust_name"]), ("계획기간(ERP)", _period(p.erp_plan_from, p.erp_plan_to), _period(plan_from, plan_to)),
                 ("계약기간(ERP)", _period(p.contract_from, p.contract_to), _period(contract_from, contract_to)),
                 ("책임부서", p.resp_dept_cd, dept_cd_), ("책임자", _user_label(s, p.resp_user_seq), _user_label(s, resp_user)), ("차수", p.erp_rev, rev)]
        for label, b, a in diffs:
            if b != a:
                h.add("프로젝트 정보", label, before=b, after=a)
        for k, v in new_vals.items():
            setattr(p, k, v)
        p.type_seq = ptype.type_seq
        p.erp_rev = rev
        p.biz_unit_cd = _biz_unit_cd(s, body, p.resp_dept_seq) or p.biz_unit_cd
        for major, cur_attr, newcd, label in (("1008", "sec_grade_cd", grade, "등급"), ("1009", "data_origin_cd", origin, "출처")):
            cur = getattr(p, cur_attr)
            if _rank(s, major, newcd) > _rank(s, major, cur):  # 낮출 수 없다(연동 계약 3절)
                h.add("프로젝트 정보", label, before=name_of(s, cur), after=name_of(s, newcd))
                setattr(p, cur_attr, newcd)
        if p.pm_user_seq != pm:
            h.add("프로젝트 정보", "PM(ERP)", before=_user_label(s, p.pm_user_seq), after=_user_label(s, pm))
            change_pm(s, p, pm, pm_no, h, sys_erp)
        if resp_user and resp_user != p.pm_user_seq and tm.member_of(s, p.pjt_seq, resp_user) is None:
            rm = tm.ensure_member(s, p.pjt_seq, resp_user, "ERP")
            tm.add_role(s, rm, "조회")
        root = next((t for t in load_tasks(s, p.pjt_seq) if t.parent_seq is None), None)
        if root is not None and root.task_name != name:
            root.task_name = name
    s.flush()
    _save_units(s, p, body, "IF-PMS-02", if_request_id, h)  # 9.1절 4: 실패하면 예외 → 전체 되돌림
    _log_event(s, pjt_seq=p.pjt_seq, pjt_no=pjt_no, if_no="IF-PMS-02", request_id=if_request_id, action="생성", rev=rev, state_seq=None,
               result="반영", detail=None)
    h.add("연동", "생성 반영" if created else "생성 반영(덮어씀)", after=f"차수 {rev}")
    if created:
        nt_put("PJ-NEW", [pm], {"pjt_seq": p.pjt_seq, "ref_table": "pj_project", "ref_seq": p.pjt_seq},
               {"pjt_name": p.pjt_name, "pjt_no": pjt_no, "pjt_seq": p.pjt_seq}, dedup_key=str(p.pjt_seq), session=s)
    # 9.1절 6: 프로젝트보다 먼저 와서 보류된 수신을 풀어 준다. 보류 행을 대기로 돌릴 뿐이라 같은 트랜잭션에서 불러도 되고,
    # 이 트랜잭션이 커밋돼야 풀린다(되돌려지면 보류도 그대로다).
    release_hold("프로젝트 없음 " + pjt_no, session=s)
    return {"processed": 1, "skipped": 0, "warnings": warnings, "errors": [], "pjt_seq": p.pjt_seq, "created": created,
            "grade_cd": p.sec_grade_cd}


def _new_root(s: Session, p: PjProject) -> WbTask:
    """빈 WBS: PROJECT 행 하나(프로젝트명, 기간은 ERP 계획기간) — 4.3절."""
    t = WbTask(task_key=str(uuid.uuid4()), pjt_seq=p.pjt_seq, parent_seq=None, sort_no=1, depth=0, disp_id=1, wbs_no="0", task_name=p.pjt_name,
               task_type_cd=cd(s, "2004", "PROJECT"), plan_from=p.erp_plan_from, plan_to=p.erp_plan_to,
               plan_days=days_inclusive(p.erp_plan_from, p.erp_plan_to), is_milestone=False, is_leaf=True, done_rate=Decimal("0.0"))
    s.add(t)
    s.flush()
    return t


# ---------------------------------------------------------------- 완료 점검 (9.1절 표)


def completion_check(s: Session, pjt_seq: int) -> tuple[list[dict], list[dict]]:
    """완료 점검. `(거부 사유, 경고)` — 각 `[{code, count, message}]`.

    거부: `GATE_OPEN`(04 `gate_open_list`), `APPROVAL_PENDING`(03 `wk_open_counts`의 진행중 승인 요청). 경고: `TASK_OPEN`(완료가 아닌 말단 작업),
    `ISSUE_OPEN`(04 `issue_summary`의 열린 이슈). 03·04가 아직 없으면 그 점검은 건너뛴다. 읽기만 한다."""
    rejects: list[dict] = []
    warns: list[dict] = []
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        gr = None
    try:
        from pms.modules.wk import services as wk
    except ImportError:
        wk = None
    if gr is not None:
        g = gr.gate_open_list(s, pjt_seq=pjt_seq) or {}
        if int(g.get("count") or 0) >= 1:
            rejects.append({"code": "GATE_OPEN", "count": int(g["count"]), "message": g.get("reason") or f"열린 게이트가 {g['count']}건 있습니다."})
    if wk is not None:
        n = int((wk.wk_open_counts(s, pjt_seq=pjt_seq) or {}).get("pending_req_cnt") or 0)
        if n >= 1:
            rejects.append({"code": "APPROVAL_PENDING", "count": n, "message": f"작업 승인 요청 {n}건이 진행중입니다"})
    tasks = load_tasks(s, pjt_seq)
    ch, types = children_map(tasks), type_cds(s)
    open_tasks = sum(1 for t in tasks if is_work_leaf(t, ch, types) and not is_done(t))
    if open_tasks:
        warns.append({"code": "TASK_OPEN", "count": open_tasks, "message": f"완료되지 않은 작업 {open_tasks}건이 남아 있습니다"})
    if gr is not None:
        n = int((gr.issue_summary(s, pjt_seq=pjt_seq) or {}).get("open_count") or 0)
        if n >= 1:
            warns.append({"code": "ISSUE_OPEN", "count": n, "message": f"열린 이슈 {n}건이 남아 있습니다"})
    return rejects, warns


def close_project(s: Session, p: PjProject, *, reason: str, by_user_seq: int) -> None:
    """완료 처리 통과 뒤의 상태 전환: 관리 상태 `종료`, 편집 잠금 강제 해제, `closed_at`, 상태 판정, 03 `wk_on_project_status`."""
    from . import lock, status

    p.mgmt_status_cd = cd(s, "2002", "종료")
    p.closed_at = clock.now()
    s.flush()
    lock.release_on_close(s, pjt_seq=p.pjt_seq)
    status.judge_project_status(s, pjt_seq=p.pjt_seq, reason=reason, by_user_seq=by_user_seq)
    _wk_on_status(s, p.pjt_seq, "종료")


def _wk_on_status(s: Session, pjt_seq: int, mgmt: str) -> None:
    try:
        from pms.modules.wk import services as wk
    except ImportError:
        return
    wk.wk_on_project_status(s, pjt_seq=pjt_seq, mgmt_status=mgmt)


def set_mgmt_status(s: Session, p: PjProject, mgmt: str, *, reason: str, by_user_seq: int) -> None:
    """관리 상태를 `홀드`·`진행`으로 바꾸고 상태를 다시 판정한다(홀드·취소들). `closed_at`은 비운다."""
    from . import status

    p.mgmt_status_cd = cd(s, "2002", mgmt)
    p.closed_at = None
    s.flush()
    status.judge_project_status(s, pjt_seq=p.pjt_seq, reason=reason, by_user_seq=by_user_seq)
    _wk_on_status(s, p.pjt_seq, mgmt)


# ---------------------------------------------------------------- IF-PMS-03 변경·종료


def _changed_labels(body: dict) -> list[str]:
    names = body.get("changed_items") if isinstance(body.get("changed_items"), list) else []
    keys = [*names, *[k for k in CHANGE_LABELS if k in body]]
    out: list[str] = []
    for k in keys:
        lab = CHANGE_LABELS.get(str(k), str(k))
        if lab not in out:
            out.append(lab)
    return out


def _apply_changes(s: Session, p: PjProject, body: dict, request_id: str | None, h: History, by: int) -> list[str]:
    """차수 변경의 바뀐 항목(기간, 납품예정일, PM, 호기)만 반영한다. 기간은 ERP 칸만 바꾸고 WBS 계획은 건드리지 않는다."""
    done: list[str] = []
    if "plan_from" in body or "plan_to" in body:
        f = _date(body["plan_from"], "plan_from") if "plan_from" in body else p.erp_plan_from
        t = _date(body["plan_to"], "plan_to") if "plan_to" in body else p.erp_plan_to
        if (f, t) != (p.erp_plan_from, p.erp_plan_to):
            h.add("프로젝트 정보", "계획기간(ERP)", before=_period(p.erp_plan_from, p.erp_plan_to), after=_period(f, t))
            p.erp_plan_from, p.erp_plan_to = f, t
            done.append("계획기간")
    if "contract_from" in body or "contract_to" in body:
        f = _date(body["contract_from"], "contract_from") if "contract_from" in body else p.contract_from
        t = _date(body["contract_to"], "contract_to") if "contract_to" in body else p.contract_to
        if (f, t) != (p.contract_from, p.contract_to):
            h.add("프로젝트 정보", "계약기간(ERP)", before=_period(p.contract_from, p.contract_to), after=_period(f, t))
            p.contract_from, p.contract_to = f, t
            done.append("계약기간")
    for major, attr, key, label in (("1008", "sec_grade_cd", "sec_grade", "등급"), ("1009", "data_origin_cd", "data_origin", "출처")):
        if body.get(key) not in (None, ""):
            newcd = _grade_cd(s, major, body[key], "사내", key)
            if _rank(s, major, newcd) > _rank(s, major, getattr(p, attr)):  # 낮출 수 없다
                h.add("프로젝트 정보", label, before=name_of(s, getattr(p, attr)), after=name_of(s, newcd))
                setattr(p, attr, newcd)
    s.flush()
    changes = _save_units(s, p, body, "IF-PMS-03", request_id, h)
    if any(c.get("change_kind") == "CREATE" for c in changes):
        done.append("호기")
    if any(c.get("change_kind") == "DELIV_DATE" for c in changes):
        done.append("납품예정일")
    return done


def receive_event(s: Session, pjt_no: str | None, body, if_request_id: str | None = None) -> dict:
    """IF-PMS-03 받는 처리 (9.1절 "변경·종료 처리" 표와 완료 점검 표).

    순번 검사(`erp_state_seq` 이하는 `무시`) → 상태에 따라: 완료(점검 통과면 종료, 걸리면 `CompletionRejected` 409), 중단(홀드),
    확정(관리 상태 종료 → 완료취소, 홀드 → 중단취소, 진행 → 차수 변경). 프로젝트가 아직 없으면 `hold_inbound`로 보류한다(IF-PMS-02 뒤 풀린다).
    출력: `{"processed", "skipped", "warnings", "errors", "pjt_seq", "action", "result", "grade_cd"}`.
    """
    if not isinstance(body, dict):
        raise Invalid("본문이 JSON 객체가 아닙니다.")
    body_no = _text(body.get("pjt_no"))
    no = body_no or _text(pjt_no)
    if not no:
        raise Invalid("프로젝트번호(pjt_no)가 없습니다.")
    if pjt_no and body_no and pjt_no != body_no:
        raise Invalid(f"주소의 프로젝트번호({pjt_no})와 본문의 프로젝트번호({body_no})가 다릅니다.")
    p = project_by_no(s, no)
    if p is None:
        raise hold_inbound("프로젝트 없음 " + no, f"{no}:{body.get('rev')}:{body.get('state_seq')}")
    st = body.get("state")
    state_name = _text(st.get("name") if isinstance(st, dict) else st)
    if state_name not in ("확정", "완료", "중단"):
        raise Invalid(f"알 수 없는 상태입니다: {state_name!r}(확정·완료·중단)", [FieldError("body", None, "state", "알 수 없는 상태입니다.")])
    seq_raw = body.get("state_seq")
    try:
        seq = int(seq_raw) if seq_raw not in (None, "") else None
    except (TypeError, ValueError):
        raise Invalid("상태 변경 순번(state_seq)이 정수가 아닙니다.") from None
    rev = _text(body.get("rev"), 2)
    mgmt = code_name(p.mgmt_status_cd, session=s)
    action = {"완료": "완료", "중단": "중단", "확정": {"종료": "완료취소", "홀드": "중단취소"}.get(mgmt, "차수 변경")}[state_name]
    # ERP가 본문에 동작(`action`)을 실어 보내면(2026-12-09부터) 그것을 따른다. 없거나 모르는 값이면 위처럼 지금 관리 상태로 가른다.
    given = {"차수변경": "차수 변경", "차수 변경": "차수 변경", "완료": "완료", "완료취소": "완료취소", "중단": "중단",
             "중단취소": "중단취소"}.get(_text(body.get("action")) or "")
    if given and (given in ("완료", "중단")) == (state_name in ("완료", "중단")):  # 상태와 동작이 서로 맞을 때만
        action = given
    labels = _changed_labels(body)
    changed_text = ", ".join(labels)[:500] or None
    sys_erp = _sys(s)
    h = History(s, p.pjt_seq, sys_erp, "연동")
    # 1) 순번 검사: 이미 처리한 순번 이하는 아무것도 하지 않고 `무시`로 200
    if not accept_seq(p.erp_state_seq, seq):
        _log_event(s, pjt_seq=p.pjt_seq, pjt_no=no, if_no="IF-PMS-03", request_id=if_request_id, action=action, rev=rev, state_seq=seq,
                   result="무시", changed_items=changed_text)
        h.add("연동", f"{action} 무시(순번)", after=f"순번 {seq} ≤ 처리한 순번 {p.erp_state_seq}")
        return {"processed": 0, "skipped": 1, "warnings": [], "errors": [], "pjt_seq": p.pjt_seq, "action": action, "result": "무시",
                "grade_cd": p.sec_grade_cd}
    # 2) PM 변경은 쓰기 전에 사번부터 확인한다(못 찾으면 422)
    new_pm = None
    if "pm_emp_no" in body:
        pm_no = _text(body.get("pm_emp_no"))
        new_pm = user_by_emp_no(pm_no, session=s) if pm_no else None
        if new_pm is None:
            msg = f"PM 사번 {pm_no or '(없음)'}을(를) PMS에서 찾을 수 없습니다. 사용자 동기화(IF-PMS-01) 뒤 다시 보내십시오."
            _record_rejection(pjt_seq=p.pjt_seq, pjt_no=no, if_no="IF-PMS-03", request_id=if_request_id, action=action, rev=rev, state_seq=seq,
                              codes=["user_not_found"], text=msg, changed_items=changed_text)
            raise UserNotFound(msg)
    warnings: list[str] = []
    errors: list[dict] = []
    result = "반영"
    # 3) 상태별 처리
    if action == "완료":
        if mgmt == "종료":
            result = "무시"
            h.add("연동", "완료 무시(이미 종료)", after=f"순번 {seq}")
        else:
            rejects, warns = completion_check(s, p.pjt_seq)
            if rejects:
                codes_ = [r["code"] for r in rejects]
                text = "; ".join(f"{r['message']} [{r['code']}]" for r in rejects)
                _record_rejection(pjt_seq=p.pjt_seq, pjt_no=no, if_no="IF-PMS-03", request_id=if_request_id, action="완료", rev=rev,
                                  state_seq=seq, codes=codes_, text=text, changed_items=changed_text)
                raise CompletionRejected(rejects)
            close_project(s, p, reason="ERP 완료", by_user_seq=sys_erp)
            for w in warns:
                errors.append({**w, "level": "warn"})
                warnings.append(f"{w['message']} [{w['code']}]")
                h.add("연동", f"완료 경고: {w['code']}", after=w["message"])
            h.add("연동", "완료 반영", after=f"관리 상태 종료{(' / ' + body['rev_reason']) if body.get('rev_reason') else ''}")
    elif action == "중단":
        if mgmt == "홀드":
            result = "무시"
            h.add("연동", "중단 무시(이미 홀드)", after=f"순번 {seq}")
        else:
            set_mgmt_status(s, p, "홀드", reason="ERP 중단", by_user_seq=sys_erp)
            h.add("연동", "중단 반영", after="관리 상태 홀드")
    elif action in ("완료취소", "중단취소"):
        set_mgmt_status(s, p, "진행", reason=f"ERP {action}", by_user_seq=sys_erp)
        h.add("연동", f"{action} 반영", after="관리 상태 진행(상태는 일정·실적으로 다시 판정)")
        _apply_changes(s, p, body, if_request_id, h, sys_erp)
    else:  # 차수 변경
        done = _apply_changes(s, p, body, if_request_id, h, sys_erp)
        if new_pm is not None and new_pm != p.pm_user_seq:
            h.add("프로젝트 정보", "PM(ERP)", before=_user_label(s, p.pm_user_seq), after=_user_label(s, new_pm))
            change_pm(s, p, new_pm, _text(body.get("pm_emp_no")), h, sys_erp)
            done.append("PM")
        if rev and rev != p.erp_rev:
            h.add("프로젝트 정보", "차수", before=p.erp_rev, after=rev)
        p.erp_change_pending = True
        shown = ", ".join(dict.fromkeys([*labels, *done])) or "차수"
        h.add("연동", "차수 변경 반영", after=f"차수 {rev or p.erp_rev}: {shown}"[:1000])
        if p.pm_user_seq:
            nt_put("PJ-ERP-CHANGE", [p.pm_user_seq], {"pjt_seq": p.pjt_seq, "ref_table": "pj_project", "ref_seq": p.pjt_seq},
                   {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "erp_rev": rev or p.erp_rev or "", "changed_items": shown,
                    "pjt_seq": p.pjt_seq}, dedup_key=f"{p.pjt_seq}:{rev}:{seq}", session=s)
    if rev:
        p.erp_rev = rev
    if result == "반영":
        p.erp_state_seq = seq if seq is not None else p.erp_state_seq
    s.flush()
    _log_event(s, pjt_seq=p.pjt_seq, pjt_no=no, if_no="IF-PMS-03", request_id=if_request_id, action=action, rev=rev, state_seq=seq,
               result=result, changed_items=changed_text)
    return {"processed": 1 if result == "반영" else 0, "skipped": 0 if result == "반영" else 1, "warnings": warnings, "errors": errors,
            "pjt_seq": p.pjt_seq, "action": action, "result": result, "grade_cd": p.sec_grade_cd}
