"""AI 허브가 부르는 ERP 인터페이스(AI 02 2절, 연동 계약 4.4절).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-01 운영 요약 | `GET /if/v1/erp/ai/ops-summary?since=&until=` | `hub-to-erp` |
| IF-AI-02 계정 상태 | `GET /if/v1/erp/ai/accounts/{emp_no}?req_emp_no=` | `hub-to-erp` |
| IF-AI-03 사원 목록 | `GET /if/v1/erp/ai/employees?changed_since=&page=` | `hub-to-erp` |
| IF-AI-04 퇴직자 계정 상태 | `POST /if/v1/erp/ai/accounts/retired` (본문 `{"emp_nos": [...]}` 1~200개) | `hub-to-erp` |
| IF-AI-09 문서 목록 | `POST /if/v1/erp/ai/docs` (본문 `{"kind", "since", "until"}` 또는 `{"kind", "keys"}`) | `hub-to-erp` |
| IF-AI-11 잠금 해제 | `POST /if/v1/erp/ai/accounts/{emp_no}/unlock` | `hubx-to-erp` |
| IF-AI-12 비밀번호 재설정 | `POST /if/v1/erp/ai/accounts/{emp_no}/password-reset` | `hubx-to-erp` |

서명 v2·허용 인터페이스(다른 계정은 403)·같은 요청 ID(409)·연동 기록은 공용 수신 장식자가 한다. 응답 모양과 등급 규칙
(통제기술은 건수만, 대외비는 자유글을 비움)은 공용 `integration/ai_read.py`가 만든다.

- 조회 응답은 자료 본문 그대로다(연동 계약 6절 "응답"의 예외). 비밀번호 해시·세션·인증번호·연동 키는 어느 칸에도 없다.
- ERP에는 첨부 열람 기록과 알림 메일이 없어 `access`·`mail` 구역은 `not_recorded: true`다(AI 03 7절 5·6).
- 계정 조치(11·12)는 Administrator 그룹을 다루지 않는다(409 `not_allowed`). 그 계정은 `erp unlock` CLI와 사람 절차로만 푼다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid
from plant_common.integration import ai_read as ai
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ....db import Base
from ...da.models import DaDept
from ...hr.models import HrEmp
from ...ifm.models import IfAccount, IfLog, IfOutbox
from ...pd.models import PdWorkorder, PdWorkResult
from ..auth_services import (
    delivery_address, is_admin_member, issue_temp_password, send_temp_password, unlock_account, unlocked_status_name,
)
from ..login import mfa_required
from ..models import (
    SyAccountChangeLog, SyJob, SyJobRun, SyLoginLog, SyUser, SyUserGroup, SyUserGroupMember,
)
from ..services import ADMIN_GROUP, account_log, login_policy

SYSTEM = "erp"
STALE_WAIT = timedelta(hours=24)  # 이보다 오래 대기 중인 건을 목록에 싣는다
KEY_DAYS = 30  # 이 날수 안에 끝나는 연동 계정


# ================================================================ IF-AI-01 운영 요약

QUEUE_FIELDS = ai.kinds(free=["last_error", "hold_reason"],
                        ops=["outbox_seq", "if_no", "direction", "peer_system", "if_key", "state", "try_count",
                             "created_at", "last_try_at"])
LOG_FIELDS = ai.kinds(free=["detail"], ops=["log_seq", "direction", "if_no", "peer_system", "account_id", "if_key",
                                            "http_status", "client_ip", "at"])
JOB_FIELDS = ai.kinds(free=["message"], ops=["run_seq", "job_code", "job_name", "started_at", "result"])
LOGIN_FIELDS = ai.kinds(ident=["user_id"],
                        ops=["kind", "at", "client_ip", "mfa", "result", "count", "last_at", "fail_count", "locked_at"])
KEY_FIELDS = ai.kinds(ops=["account_id", "peer_system", "direction", "valid_to", "days_left"])

def _origin_of(s: Session, src_table: str | None, src_seq: int | None) -> int | None:
    """대기열 건의 출처: 원천 표(`src_table`)에 `data_origin`이 있으면 그 행의 값. 조인이 안 되면 `None`(허브가 발주처 제공으로 본다)."""
    if not src_table or src_seq is None:
        return None
    t = Base.metadata.tables.get(src_table)
    if t is None or "data_origin" not in t.c:
        return None
    pk = list(t.primary_key.columns)
    if len(pk) != 1:
        return None
    return s.execute(select(t.c.data_origin).where(pk[0] == src_seq)).scalar()


def _if_queue(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(QUEUE_FIELDS)
    names = ("대기", "처리중", "실패", "보류")
    by_state = {n: 0 for n in names}
    st = {code("1010", n, session=s): n for n in names}
    for state_cd, n in s.execute(select(IfOutbox.state, func.count()).where(IfOutbox.state.in_(list(st)))
                                 .group_by(IfOutbox.state)):
        by_state[st[state_cd]] = int(n)
    sec.set("by_state", by_state)
    stale_before = w.until - STALE_WAIT
    q = select(IfOutbox).where(IfOutbox.state.in_([code("1010", "실패", session=s), code("1010", "보류", session=s)]))
    rows = list(s.scalars(q))
    rows += list(s.scalars(select(IfOutbox).where(IfOutbox.state == code("1010", "대기", session=s),
                                                  IfOutbox.created_at < stale_before)))
    sec.set("stale_waiting", sum(1 for r in rows if code_name(r.state) == "대기"))
    for r in rows:
        at = r.last_try_at or r.created_at
        sec.add({"outbox_seq": r.outbox_seq, "if_no": r.if_no, "direction": code_name(r.direction),
                 "peer_system": code_name(r.peer_system) if r.peer_system else None, "if_key": r.if_key,
                 "state": code_name(r.state), "try_count": r.try_count, "last_error": r.last_error,
                 "hold_reason": r.hold_reason, "created_at": r.created_at, "last_try_at": r.last_try_at},
                grade=r.sec_grade, origin=_origin_of(s, r.src_table, r.src_seq), at=at)
    return sec


def _if_log(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOG_FIELDS)
    by_result = {"성공": 0, "4xx": 0, "401": 0, "5xx": 0, "기타": 0}  # 4xx는 401을 뺀 것, 기타는 상태 없음(연결 오류 등)
    biz = 0  # 업무 연동 수: IF-AI(허브가 부르는 조회) 행을 뺀 것. 허브의 0건 점검이 조회 호출에 가려지지 않게 한다
    rows = s.scalars(select(IfLog).where(IfLog.started_at >= w.since, IfLog.started_at <= w.until))
    for r in rows:
        h = r.http_status
        biz += not (r.if_no or "").startswith("IF-AI-")
        k = ("성공" if h and 200 <= h < 300 else "401" if h == 401 else "4xx" if h and 400 <= h < 500
             else "5xx" if h and h >= 500 else "기타")
        by_result[k] += 1
        if k in ("401", "5xx"):
            sec.add({"log_seq": r.log_seq, "direction": code_name(r.direction), "if_no": r.if_no,
                     "peer_system": code_name(r.peer_system) if r.peer_system else None, "account_id": r.account_id,
                     "if_key": r.if_key, "http_status": h, "detail": r.erp_detail or r.agent_detail,
                     "client_ip": r.client_ip, "at": r.started_at},
                    # 기록 본문이 요약이면(대외비 이상) 자유글을 비운다. 그 밖은 운영 기록(사내·자사)
                    grade=ai.GRADE_SECRET if r.body_is_summary else ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN,
                    at=r.started_at)
    sec.set("by_result", by_result)
    sec.set("total", sum(by_result.values()))
    sec.set("biz_total", biz)
    return sec


def _run_result(r: SyJobRun) -> str:
    vals = {r.agent_result, r.erp_result}
    return "실패" if "실패" in vals else "경고" if "경고" in vals else "성공" if vals & {"성공"} else "진행"


def _jobs(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(JOB_FIELDS)
    runs = s.execute(select(SyJobRun, SyJob).join(SyJob, SyJob.job_seq == SyJobRun.job_seq)
                     .where(SyJobRun.started_at >= w.since, SyJobRun.started_at <= w.until)).all()
    sec.set("runs", len(runs))
    failed = warned = 0
    for r, j in runs:
        res = _run_result(r)
        if res not in ("실패", "경고"):
            continue
        failed += res == "실패"
        warned += res == "경고"
        sec.add({"run_seq": r.run_seq, "job_code": j.task_name, "job_name": j.job_name, "started_at": r.started_at,
                 "result": res, "message": r.erp_detail or r.agent_detail},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.started_at)
    sec.set("failed", failed)
    sec.set("warned", warned)
    return sec


def _locked_at(s: Session, user_seq: int) -> datetime | None:
    """잠긴 시각: 그 사용자의 마지막 `로그인상태변경` 기록 중 잠김으로 바뀐 것."""
    q = (select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == user_seq,
                                          SyAccountChangeLog.work_kind == code("1006", "로그인상태변경", session=s))
         .order_by(SyAccountChangeLog.work_at.desc(), SyAccountChangeLog.log_seq.desc()))
    for lg in s.scalars(q.limit(20)):
        if lg.detail and '"잠김"]' in lg.detail.replace(" ", ""):
            return lg.work_at
    return None


def _admin_user_seqs(s: Session) -> set[int]:
    q = (select(SyUserGroupMember.user_seq).join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(SyUserGroup.group_name == ADMIN_GROUP))
    return set(s.scalars(q))


def _logins(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOGIN_FIELDS, lists=("items", "fail_top", "locked"))
    sec.set("mfa_supported", True)
    ok = code("1022", "성공", session=s)
    mfa_fail = code("1022", "2단계인증실패", session=s)
    admins = _admin_user_seqs(s)
    users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser))}
    rows = list(s.scalars(select(SyLoginLog).where(SyLoginLog.login_at >= w.since, SyLoginLog.login_at <= w.until)))
    fails: dict[str, list[datetime]] = {}
    n_fail = n_mfa_fail = n_admin = 0
    for r in rows:
        uid = users.get(r.user_seq) if r.user_seq else r.input_user_id  # 없는 사용자는 기록이 이미 가린 입력값
        if r.result != ok:
            n_fail += 1
            fails.setdefault(uid or "(없음)", []).append(r.login_at)
        if r.result == mfa_fail:
            n_mfa_fail += 1
            sec.add({"kind": "2단계인증실패", "user_id": uid, "at": r.login_at, "client_ip": r.client_ip,
                     "result": code_name(r.result)}, grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.login_at)
        elif r.result == ok and r.user_seq in admins:
            n_admin += 1
            sec.add({"kind": "관리자로그인", "user_id": uid, "at": r.login_at, "client_ip": r.client_ip,
                     "mfa": r.mfa_method is not None, "result": code_name(r.result)},
                    grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.login_at)
    for uid, times in sorted(fails.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:5]:
        sec.add({"user_id": uid, "count": len(times), "last_at": max(times)}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="fail_top", at=max(times))
    locked = list(s.scalars(select(SyUser).where(SyUser.login_status == code("1001", "잠김", session=s),
                                                 SyUser.is_deleted == False)))  # noqa: E712
    for u in locked:
        la = _locked_at(s, u.user_seq)
        sec.add({"user_id": u.user_id, "fail_count": u.fail_count, "locked_at": la}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="locked", at=la)
    sec.set("failed_logins", n_fail)
    sec.set("mfa_failed", n_mfa_fail)
    sec.set("admin_logins", n_admin)
    sec.set("locked_accounts", len(locked))
    return sec


def _keys(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(KEY_FIELDS)
    today = w.until.date()
    q = select(IfAccount).where(IfAccount.use_yn == True, IfAccount.valid_to.is_not(None),  # noqa: E712
                                IfAccount.valid_to >= today, IfAccount.valid_to <= today + timedelta(days=KEY_DAYS))
    for a in s.scalars(q):
        sec.add({"account_id": a.account_id, "peer_system": code_name(a.peer_system), "direction": code_name(a.direction),
                 "valid_to": a.valid_to, "days_left": (a.valid_to - today).days},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN,
                at=datetime.combine(a.valid_to, datetime.min.time()))
    sec.set("expiring", len(sec.lists["items"]))
    return sec


@if_endpoint("IF-AI-01", "/erp/ai/ops-summary", method="GET")
def ops_summary(req: InboundRequest) -> InboundResult:
    w = ai.parse_window(req.query)
    s = req.session
    data = ai.envelope(SYSTEM, w, {
        "if_queue": _if_queue(s, w),
        "if_log": _if_log(s, w),
        "jobs": _jobs(s, w),
        "logins": _logins(s, w),
        "access": ai.Section.not_recorded(),  # ERP에는 첨부 열람 기록이 없다
        "mail": ai.Section.not_recorded(),  # ERP에는 알림 메일이 없다
        "keys": _keys(s, w),
    })
    return InboundResult(processed=1, if_key=f"{ai.iso(w.since)}~{ai.iso(w.until)}", data=data)


# ================================================================ IF-AI-02 계정 상태

ACCOUNT_FIELDS = ai.kinds(
    ident=["emp_no", "user_id"],
    ops=["employee_exists", "exists", "status", "status_raw", "locked_at", "fail_count", "last_login_at", "pw_changed_at",
         "pw_expires_at", "mfa_target", "groups", "external", "employment"])


def _user_of(s: Session, emp_no: str) -> tuple[HrEmp | None, SyUser | None]:
    emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first()
    if emp is None:
        return None, None
    u = s.scalars(select(SyUser).where(SyUser.emp_seq == emp.emp_seq, SyUser.is_deleted == False)).first()  # noqa: E712
    return emp, u


@if_endpoint("IF-AI-02", "/erp/ai/accounts/{emp_no}", method="GET")
def account_status(req: InboundRequest) -> InboundResult:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    req_emp_no = req.query.get("req_emp_no")
    ai.check_target(emp_no, req_emp_no)
    emp, u = _user_of(s, emp_no)
    data: dict = {"emp_no": emp_no, "employee_exists": emp is not None, "exists": u is not None,
                  "employment": code_name(emp.work_status) if emp is not None and emp.work_status else None}
    if u is None:
        data.update(user_id=None, status=ai.STATUS_NONE, status_raw=None)
    else:
        p = login_policy(s, u.company_seq)
        raw = code_name(u.login_status) if u.login_status else None
        groups = list(s.scalars(select(SyUserGroup.group_name)
                                .join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
                                .where(SyUserGroupMember.user_seq == u.user_seq).order_by(SyUserGroup.group_name)))
        data.update(
            user_id=u.user_id, status=ai.common_status(raw), status_raw=raw,
            locked_at=_locked_at(s, u.user_seq) if raw == "잠김" else None, fail_count=u.fail_count,
            last_login_at=u.last_login_at, pw_changed_at=u.pw_changed_at,
            pw_expires_at=(u.pw_changed_at + timedelta(days=int(p.pw_valid_days)))
            if (u.pw_changed_at and p.pw_valid_days) else None,
            mfa_target=mfa_required(s, u), groups=groups,
            external=code_name(u.user_kind) == "외부사원" if u.user_kind else (
                code_name(emp.emp_kind) == "외부사원" if emp.emp_kind else False))
    # 기록의 연동 키에 요청자 사번을 남긴다(02 2.3절)
    return InboundResult(processed=1, if_key=f"{emp_no}:{req_emp_no}",
                         data=ai.record_response(SYSTEM, data, ACCOUNT_FIELDS))


# ================================================================ IF-AI-04 퇴직자 계정 상태

@if_endpoint("IF-AI-04", "/erp/ai/accounts/retired")
def retired_accounts(req: InboundRequest) -> InboundResult:
    """사번 목록(1~200)의 계정 상태. 요청자 = 대상 검사(`check_target`)를 하지 않는 대신 이름·부서·그룹 등은 싣지 않는다.
    받는 쪽은 퇴직 여부를 따지지 않는다(허브가 ERP 원본으로 정한다)."""
    emp_nos = ai.parse_emp_nos(req.payload)
    items = []
    for no in emp_nos:
        _emp, u = _user_of(req.session, no)
        items.append(ai.retired_item(no, exists=u is not None,
                                     raw_status=code_name(u.login_status) if u is not None and u.login_status else None,
                                     last_login_at=u.last_login_at if u is not None else None))
    return InboundResult(processed=len(items), if_key=f"{len(items)}명", data={"items": items})


# ================================================================ IF-AI-09 문서 목록

DOC_KINDS = ("workorder", "result")


@if_endpoint("IF-AI-09", "/erp/ai/docs")
def docs(req: InboundRequest) -> InboundResult:
    """시스템 간 문서 대사용 목록(AI 28 1.1절). 문서 번호·상태·순번·기준 시각만 싣는다.

    - `workorder`: MES로 통지한 작업지시. IF-MES-02·08은 `enqueue_workorder`·`enqueue_rework`가 통지 순번(`mes_notice_seq`)을
      1 올리며 쌓으므로 `mes_notice_seq >= 1`이면 MES로 가는 작업지시다. key = 작업지시번호, at = 만든 시각.
    - `result`: MES에서 받은 실적(`source` MES). key = 실적번호, seq = MES 통지 순번, at = 받은 시각, 상태는 취소 여부.
    """
    q = ai.parse_doc_query(req.payload, DOC_KINDS)
    s = req.session
    if q.kind == "workorder":
        t, key_c, at_c = PdWorkorder, PdWorkorder.wo_no, PdWorkorder.created_at
        sel = select(PdWorkorder.wo_no, PdWorkorder.status, PdWorkorder.mes_notice_seq, PdWorkorder.created_at).where(
            PdWorkorder.mes_notice_seq >= 1)
        shape = lambda r: (r[0], code_name(r[1]) if r[1] else None, r[2], r[3])  # noqa: E731
    else:
        t, key_c, at_c = PdWorkResult, PdWorkResult.result_no, PdWorkResult.mes_recv_at
        sel = select(PdWorkResult.result_no, PdWorkResult.is_canceled, PdWorkResult.mes_seq_no, PdWorkResult.mes_recv_at).where(
            PdWorkResult.source == code("6013", "MES", session=s))
        shape = lambda r: (r[0], "취소" if r[1] else "정상", r[2], r[3])  # noqa: E731
    if q.keys is not None:
        rows = [shape(r) for r in s.execute(sel.where(key_c.in_(q.keys)))]
        order = {k: i for i, k in enumerate(q.keys)}
        rows.sort(key=lambda r: order[r[0]])
        truncated = False
    else:
        got = [shape(r) for r in s.execute(sel.where(at_c >= q.since, at_c <= q.until).order_by(at_c, key_c)
                                           .limit(ai.DOCS_MAX_ITEMS + 1))]
        truncated = len(got) > ai.DOCS_MAX_ITEMS
        rows = got[: ai.DOCS_MAX_ITEMS]
    return InboundResult(processed=len(rows), if_key=f"{q.kind}:{'키 ' + str(len(q.keys)) if q.keys is not None else ai.iso(q.since) + '~' + ai.iso(q.until)}",
                         data=ai.doc_response(rows, truncated=truncated))


# ================================================================ IF-AI-03 사원 목록

EMP_FIELDS = ai.kinds(ident=["emp_no", "emp_name", "email"],
                      ops=["dept_cd", "dept_name", "employ_type", "emp_kind", "work_status", "changed_at"])


@if_endpoint("IF-AI-03", "/erp/ai/employees", method="GET")
def employees(req: InboundRequest) -> InboundResult:
    """사번 순, 한 쪽 500행. 휴대전화·주소·생년월일은 싣지 않는다. 요청 본문이 없어 연동 기록에는 응답 본문이 남지 않는다."""
    s = req.session
    since = ai.parse_time(req.query.get("changed_since"), "changed_since")
    page = ai.parse_page(req.query)
    changed = func.coalesce(HrEmp.updated_at, HrEmp.created_at)
    base = select(HrEmp)
    if since is not None:
        base = base.where(changed >= since)
    total = int(s.scalar(select(func.count()).select_from(base.subquery())) or 0)
    emps = list(s.scalars(base.order_by(HrEmp.emp_no).offset((page - 1) * ai.PAGE_SIZE).limit(ai.PAGE_SIZE)))
    depts = {d.dept_seq: d for d in s.scalars(select(DaDept).where(DaDept.dept_seq.in_(
        {e.dept_seq for e in emps if e.dept_seq})))} if emps else {}
    rows = []
    for e in emps:
        d = depts.get(e.dept_seq)
        rows.append({"emp_no": e.emp_no, "emp_name": e.emp_name, "dept_cd": d.dept_cd if d else None,
                     "dept_name": d.dept_name if d else None,
                     "employ_type": code_name(e.employ_type) if e.employ_type else None,
                     "emp_kind": code_name(e.emp_kind) if e.emp_kind else None,
                     "work_status": code_name(e.work_status) if e.work_status else None,
                     "email": e.email, "changed_at": e.updated_at or e.created_at})
    data = ai.page_response(SYSTEM, rows, EMP_FIELDS, page=page, total=total,
                            changed_since=ai.iso(since) if since else None)
    return InboundResult(processed=len(rows), if_key=f"{ai.iso(since) if since else '전체'}:p{page}", data=data)


# ================================================================ IF-AI-11 잠금 해제, IF-AI-12 비밀번호 재설정

def _approval_key(p) -> str | None:
    return str(p.get("approval_no"))[:100] if isinstance(p, dict) and p.get("approval_no") else None


def _target(s: Session, emp_no: str, what: str) -> tuple[HrEmp | None, SyUser | None]:
    emp, u = _user_of(s, emp_no)
    if u is not None and is_admin_member(s, u.user_seq):
        raise Conflict(f"{ADMIN_GROUP} 그룹 계정은 연동으로 {what}할 수 없습니다(CLI와 사람 절차로만).", code="not_allowed")
    return emp, u


@if_endpoint("IF-AI-11", "/erp/ai/accounts/{emp_no}/unlock", key_of=_approval_key)
def unlock(req: InboundRequest) -> InboundResult:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    _emp, u = _target(s, emp_no, "잠금 해제")
    raw = code_name(u.login_status) if u is not None and u.login_status else None
    if u is None or raw != "잠김":
        raise Conflict(f"잠긴 계정이 아닙니다(상태 {ai.common_status(raw)}).", code="not_locked",
                       status_now=ai.common_status(raw))
    # 행위자: 변경 이력은 수신 장식자의 맥락(`연동:hubx-to-erp`), 계정 변경 기록은 세부에 승인 번호·승인자
    old, new = unlock_account(s, u, a.detail(req.account_id))
    return InboundResult(processed=1, if_key=a.approval_no, data={
        "result": "ok", "status_before": ai.common_status(old), "status_after": ai.common_status(new),
        "status_before_raw": old, "status_after_raw": new})


@if_endpoint("IF-AI-12", "/erp/ai/accounts/{emp_no}/password-reset", key_of=_approval_key)
def password_reset(req: InboundRequest) -> InboundResult:
    """기존 초기화(사용자비밀번호수정 [초기화])와 같은 처리로 본인 메일에 임시 비밀번호를 보낸다. 잠겼으면 함께 푼다.
    비밀번호는 응답·연동 기록·계정 변경 기록 어디에도 없다(메일 본문에만)."""
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    emp, u = _target(s, emp_no, "비밀번호를 재설정")
    raw = code_name(u.login_status) if u is not None and u.login_status else None
    status = ai.common_status(raw)
    if status not in (ai.STATUS_ACTIVE, ai.STATUS_LOCKED):
        raise Conflict(f"비밀번호를 재설정할 수 없는 상태입니다({status}).", code="not_allowed", status_now=status)
    if emp is not None and emp.work_status and code_name(emp.work_status) == "퇴직":
        raise Conflict("퇴직자는 비밀번호를 재설정할 수 없습니다.", code="not_allowed", status_now=status)
    to = delivery_address(s, u)
    if not to:
        raise Invalid("임시 비밀번호를 보낼 메일 주소가 없습니다.", code="메일없음")
    u.fail_count = 0
    u.login_status = code("1001", unlocked_status_name(u), session=s)
    pw = issue_temp_password(s, u)  # set_password가 `패스워드변경` 기록과 세션 끊기를 한다
    new = code_name(u.login_status)
    account_log(s, "초기화", u.user_seq, {"login_status": [raw, new], "fail_count": 0, "method": "임시비밀번호",
                                        **a.detail(req.account_id)})
    s.flush()
    send_temp_password(s, u, pw, to)
    return InboundResult(processed=1, if_key=a.approval_no, data={
        "result": "ok", "method": "임시비밀번호", "mailed_to": ai.mask_email(to),
        "status_before": status, "status_after": ai.common_status(new)})
