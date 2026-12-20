"""AI 허브가 부르는 MES 인터페이스(AI 02 2절, 연동 계약 4.4절).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-01 운영 요약 | `GET /if/v1/mes/ai/ops-summary?since=&until=` | `hub-to-mes` |
| IF-AI-02 계정 상태 | `GET /if/v1/mes/ai/accounts/{emp_no}?req_emp_no=` | `hub-to-mes` |
| IF-AI-04 퇴직자 계정 상태 | `POST /if/v1/mes/ai/accounts/retired` (본문 `{"emp_nos": [...]}` 1~200개) | `hub-to-mes` |
| IF-AI-09 문서 목록 | `POST /if/v1/mes/ai/docs` (본문 `{"kind", "since", "until"}` 또는 `{"kind", "keys"}`) | `hub-to-mes` |
| IF-AI-11 잠금 해제 | `POST /if/v1/mes/ai/accounts/{emp_no}/unlock` | `hubx-to-mes` |
| IF-AI-12 비밀번호 재설정 | `POST /if/v1/mes/ai/accounts/{emp_no}/password-reset` | `hubx-to-mes` |
| IF-AI-28 RT 영상 가져오기 | `GET /if/v1/mes/ai/nde-media/{attach_seq}` | `hub-to-mes` |
| IF-AI-27 RT 선판독 결과 | `POST /if/v1/mes/ai/rt-results` | `hubr-to-mes` |

IF-AI-27·28(RT 필름 AI 선판독, AI 09)의 처리는 `qi/nde_ai.py`에 있다(`qi/interfaces/rt_ai.py`가 불러와 등록한다). MES가 허브에 보내는
IF-AI-26(`POST /if/v1/hub/rt/requests`, 계정 `mes-to-hub`)도 거기서 쌓는다.

MES에는 IF-AI-03(사원 목록)이 없다. 서명 v2·허용 인터페이스(다른 계정은 403)·같은 요청 ID(409)·연동 기록은 MES 자체 수신
장식자(`ifm/services.py`)가 한다. 이 장식자는 건수 형식 응답만 돌려주므로 `InboundData`로 자료 본문을 돌려주게 늘렸다.
응답 모양과 등급 규칙(통제기술은 건수만, 대외비는 자유글을 비움)은 공용 `integration/ai_read.py`가 만든다.

- MES에는 2단계 인증이 없다: `logins.mfa_supported: false`.
- 계정 조치(11·12)는 **관리 화면 계정**만 다룬다. POP PIN은 반장이 푼다([기존]). 설치 관리자(`mesadmin`, `is_super`)와
  SYSADMIN 그룹 계정은 409 `not_allowed`: 사람 절차로만 푼다.
- 비밀번호 해시·세션·인증번호·연동 키·PIN 해시는 어느 칸에도 없다(칸을 정의하지 않으면 `Section.add`가 거절한다).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid
from plant_common.integration import ai_read as ai

from ....db import Base
from ...ifm.models import IfAccount, IfLog, IfOutbox
from ...ifm.services import InboundData, InboundRequest, if_endpoint
from ...md.models import MdWorker
from ...nt.models import NtMail
from ...pp.models import PpResult
from ...wo.models import WoWorkorder
from ..admin_services import deliver_temp_password, is_retired, issue_temp_password
from ..models import (
    SyAccountChangeLog, SyAttachGroup, SyDocViewLog, SyJob, SyJobRun, SyLoginLog, SyPopLoginLog, SyUser, SyUserGroup,
    SyUserGroupMember, SyWorkerPin,
)
from ..services import GROUP_SYSADMIN, account_log, grade_level, login_policy

SYSTEM = "mes"
STALE_WAIT = timedelta(hours=24)  # 이보다 오래 대기 중인 건을 목록에 싣는다
KEY_DAYS = 30  # 이 날수 안에 끝나는 연동 계정
ORIGIN_LEVEL = {"자사": ai.ORIGIN_OWN, "발주처 제공": ai.ORIGIN_CLIENT, "라이선서 제공": ai.ORIGIN_LICENSOR}  # 1512


# ---------------------------------------------------------------- 등급·출처 코드 → 수준 정수

def _grade(s: Session, cd: str | None) -> int | None:
    """등급 코드(1511) → 수준 1~4. 비었거나 읽지 못하면 `None`(공용이 대외비로 본다)."""
    if not cd:
        return None
    try:
        lv = grade_level(cd, session=s)
    except Exception:  # noqa: BLE001 - 등급을 읽지 못하면 대외비로 본다(개요 3.2절)
        return None
    return lv or None


def _origin(cd: str | None) -> int | None:
    return ORIGIN_LEVEL.get(code_name(cd)) if cd else None


def _origin_of(s: Session, src_table: str | None, src_seq: int | None) -> int | None:
    """원천 표(`src_table`)에 `data_origin`이 있으면 그 행의 값. 조인이 안 되면 `None`(허브가 발주처 제공으로 본다)."""
    if not src_table or src_seq is None:
        return None
    t = Base.metadata.tables.get(src_table)
    if t is None or "data_origin" not in t.c:
        return None
    pk = list(t.primary_key.columns)
    if len(pk) != 1:
        return None
    return _origin(s.execute(select(t.c.data_origin).where(pk[0] == src_seq)).scalar())


# ================================================================ IF-AI-01 운영 요약

QUEUE_FIELDS = ai.kinds(free=["last_error", "hold_reason"],
                        ops=["outbox_seq", "if_no", "direction", "if_key", "state", "try_count", "created_at",
                             "last_try_at"])
LOG_FIELDS = ai.kinds(free=["detail"], ops=["log_seq", "direction", "if_no", "account_id", "if_key", "http_status",
                                            "client_ip", "at"])
JOB_FIELDS = ai.kinds(free=["message"], ops=["run_seq", "job_code", "job_name", "started_at", "result"])
LOGIN_FIELDS = ai.kinds(ident=["user_id"],
                        ops=["kind", "at", "client_ip", "mfa", "result", "count", "last_at", "fail_count", "locked_at"])
ACCESS_FIELDS = ai.kinds(ident=["user_id", "emp_no"], free=["deny_reason"],
                         ops=["view_seq", "doc_kind", "doc_table", "doc_ref", "channel", "term_seq", "client_ip", "at"])
MAIL_FIELDS = ai.kinds(ident=["to_addr"], free=["subject", "last_error"],
                       ops=["mail_seq", "mail_group", "try_count", "at"])
KEY_FIELDS = ai.kinds(ops=["account_id", "direction", "valid_to", "days_left"])


def _if_queue(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(QUEUE_FIELDS)
    names = ("대기", "처리중", "실패", "보류")
    by_state = {n: 0 for n in names}
    st = {code("1516", n, session=s): n for n in names}
    for state_cd, n in s.execute(select(IfOutbox.state, func.count()).where(IfOutbox.state.in_(list(st)))
                                 .group_by(IfOutbox.state)):
        by_state[st[state_cd]] = int(n)
    sec.set("by_state", by_state)
    stale_before = w.until - STALE_WAIT
    rows = list(s.scalars(select(IfOutbox).where(
        IfOutbox.state.in_([code("1516", "실패", session=s), code("1516", "보류", session=s)]))))
    rows += list(s.scalars(select(IfOutbox).where(IfOutbox.state == code("1516", "대기", session=s),
                                                  IfOutbox.created_at < stale_before)))
    sec.set("stale_waiting", sum(1 for r in rows if code_name(r.state) == "대기"))
    for r in rows:
        at = r.last_try_at or r.created_at
        sec.add({"outbox_seq": r.outbox_seq, "if_no": r.if_no, "direction": code_name(r.direction), "if_key": r.if_key,
                 "state": code_name(r.state), "try_count": r.try_count, "last_error": r.last_error,
                 "hold_reason": r.hold_reason, "created_at": r.created_at, "last_try_at": r.last_try_at},
                grade=_grade(s, r.sec_grade), origin=_origin_of(s, r.src_table, r.src_seq), at=at)
    return sec


def _if_log(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOG_FIELDS)
    by_result = {"성공": 0, "4xx": 0, "401": 0, "5xx": 0, "기타": 0}  # 4xx는 401을 뺀 것, 기타는 상태 없음(연결 오류 등)
    biz = 0
    rows = s.scalars(select(IfLog).where(IfLog.started_at >= w.since, IfLog.started_at <= w.until))
    for r in rows:
        h = r.http_status
        k = ("성공" if h and 200 <= h < 300 else "401" if h == 401 else "4xx" if h and 400 <= h < 500
             else "5xx" if h and h >= 500 else "기타")
        by_result[k] += 1
        biz += not (r.if_no or "").startswith("IF-AI-")  # 업무 연동 수: IF-AI 행(허브 조회)을 뺀다
        if k in ("401", "5xx"):
            sec.add({"log_seq": r.log_seq, "direction": code_name(r.direction), "if_no": r.if_no,
                     "account_id": r.account_id, "if_key": r.if_key, "http_status": h,
                     "detail": r.mes_detail or r.agent_detail, "client_ip": r.client_ip, "at": r.started_at},
                    # 기록 본문이 요약이면(대외비 이상) 자유글을 비운다. 그 밖은 운영 기록(사내·자사)
                    grade=ai.GRADE_SECRET if r.body_is_summary else ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN,
                    at=r.started_at)
    sec.set("by_result", by_result)
    sec.set("total", sum(by_result.values()))
    sec.set("biz_total", biz)
    return sec


def _run_result(r: SyJobRun) -> str:
    vals = {code_name(r.agent_result) if r.agent_result else None, code_name(r.mes_result) if r.mes_result else None}
    return "실패" if "실패" in vals else "경고" if "경고" in vals else "성공" if "성공" in vals else "진행"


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
                 "result": res, "message": r.mes_detail or r.agent_detail},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.started_at)
    sec.set("failed", failed)
    sec.set("warned", warned)
    return sec


def _locked_at(s: Session, user_seq: int) -> datetime | None:
    """잠긴 시각: 그 사용자의 마지막 `상태변경` 기록 중 잠김으로 바뀐 것."""
    q = (select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "사용자",
                                          SyAccountChangeLog.target_seq == user_seq,
                                          SyAccountChangeLog.work_kind == code("1530", "상태변경", session=s))
         .order_by(SyAccountChangeLog.work_at.desc(), SyAccountChangeLog.log_seq.desc()))
    for lg in s.scalars(q.limit(20)):
        try:
            st = json.loads(lg.detail or "{}").get("user_status")
        except ValueError:
            continue
        if isinstance(st, list) and len(st) == 2 and st[1] == "잠김":
            return lg.work_at
    return None


def _is_admin(s: Session, u: SyUser) -> bool:
    """설치 관리자(`is_super`)이거나 SYSADMIN 그룹 구성원이면 참."""
    if u.is_super:
        return True
    if u.worker_seq is None:
        return False
    q = (select(func.count()).select_from(SyUserGroupMember)
         .join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(SyUserGroupMember.worker_seq == u.worker_seq, SyUserGroup.group_cd == GROUP_SYSADMIN))
    return bool(s.scalar(q))


def _admin_user_seqs(s: Session) -> set[int]:
    q = (select(SyUser.user_seq).outerjoin(SyUserGroupMember, SyUserGroupMember.worker_seq == SyUser.worker_seq)
         .outerjoin(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(or_(SyUser.is_super == True, SyUserGroup.group_cd == GROUP_SYSADMIN)))  # noqa: E712
    return set(s.scalars(q))


def _logins(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOGIN_FIELDS, lists=("items", "fail_top", "locked"))
    sec.set("mfa_supported", False)  # MES에는 2단계 인증이 없다
    ok = code("1502", "성공", session=s)
    admins = _admin_user_seqs(s)
    users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser))}
    rows = list(s.scalars(select(SyLoginLog).where(SyLoginLog.login_at >= w.since, SyLoginLog.login_at <= w.until)))
    fails: dict[str, list[datetime]] = {}
    n_fail = n_admin = 0
    for r in rows:
        uid = users.get(r.user_seq) if r.user_seq else r.input_user_id  # 없는 사용자는 기록이 이미 가린 입력값
        if r.result != ok:
            n_fail += 1
            fails.setdefault(uid or "(없음)", []).append(r.login_at)
        elif r.user_seq in admins:
            n_admin += 1
            sec.add({"kind": "관리자로그인", "user_id": uid, "at": r.login_at, "client_ip": r.client_ip, "mfa": False,
                     "result": code_name(r.result)}, grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.login_at)
    for uid, times in sorted(fails.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:5]:
        sec.add({"user_id": uid, "count": len(times), "last_at": max(times)}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="fail_top", at=max(times))
    locked = list(s.scalars(select(SyUser).where(SyUser.user_status == code("1501", "잠김", session=s),
                                                 SyUser.is_deleted == False)))  # noqa: E712
    for u in locked:
        la = _locked_at(s, u.user_seq)
        sec.add({"user_id": u.user_id, "fail_count": u.fail_count, "locked_at": la}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="locked", at=la)
    sec.set("failed_logins", n_fail)
    sec.set("mfa_failed", 0)
    sec.set("admin_logins", n_admin)
    sec.set("locked_accounts", len(locked))
    # POP 로그인 기록과 PIN 잠김은 건수만 싣는다(사번이 든 목록은 싣지 않는다)
    pop_ok = code("1503", "성공", session=s)
    pop = list(s.scalars(select(SyPopLoginLog.result).where(SyPopLoginLog.attempt_at >= w.since,
                                                            SyPopLoginLog.attempt_at <= w.until)))
    sec.set("pop_logins", len(pop))
    sec.set("pop_failed_logins", sum(1 for r in pop if r != pop_ok))
    sec.set("pop_pin_locked", int(s.scalar(select(func.count()).select_from(SyWorkerPin)
                                           .where(SyWorkerPin.locked_at.is_not(None))) or 0))
    return sec


def _access(s: Session, w: ai.Window) -> ai.Section:
    """문서 열람 기록(`sy_doc_view_log`): 거부 건수와 항목. 통제기술은 목록에 넣지 않고 `grade4_denied`·`grade4_downloaded`로 센다."""
    sec = ai.Section(ACCESS_FIELDS, grade4_keys=("grade4_denied", "grade4_downloaded"))
    denied_cd, down_cd = code("1513", "거부", session=s), code("1513", "내려받기", session=s)
    users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser))}
    emps = {x.worker_seq: x.emp_no for x in s.scalars(select(MdWorker))}
    rows = list(s.scalars(select(SyDocViewLog).where(SyDocViewLog.viewed_at >= w.since, SyDocViewLog.viewed_at <= w.until)))
    n_denied = n_down = 0
    for r in rows:
        grade = _grade(s, r.sec_grade)
        if r.result == down_cd:
            n_down += 1
            if grade == ai.GRADE_CONTROLLED:
                sec.count("grade4_downloaded")
            continue
        if r.result != denied_cd:
            continue
        n_denied += 1
        origin = _origin_of(s, r.doc_table, r.doc_rev_seq)
        if origin is None and r.attach_group_seq:
            g = s.get(SyAttachGroup, r.attach_group_seq)
            origin = _origin(g.data_origin) if g is not None else None
        sec.add({"view_seq": r.view_seq, "doc_kind": code_name(r.doc_kind) if r.doc_kind else None,
                 "doc_table": r.doc_table, "doc_ref": r.doc_rev_seq if r.doc_rev_seq is not None else r.attach_group_seq,
                 "user_id": users.get(r.user_seq) if r.user_seq else None, "emp_no": emps.get(r.worker_seq),
                 "channel": code_name(r.channel), "term_seq": r.term_seq, "client_ip": r.client_ip,
                 "deny_reason": r.deny_reason, "at": r.viewed_at},
                grade=grade, origin=origin, at=r.viewed_at, grade4_key="grade4_denied")
    sec.set("total", len(rows))
    sec.set("denied", n_denied)
    sec.set("downloaded", n_down)
    return sec


def _mail(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(MAIL_FIELDS)
    names = {code("1525", n, session=s): n for n in ("발송", "실패", "기록만")}
    counts = {"sent": 0, "failed": 0, "log_only": 0}
    key = {"발송": "sent", "실패": "failed", "기록만": "log_only"}
    rows = list(s.scalars(select(NtMail).where(NtMail.queued_at >= w.since, NtMail.queued_at <= w.until)))
    for r in rows:
        n = names.get(r.status)
        if n is None:
            continue
        counts[key[n]] += 1
        if n == "실패":
            sec.add({"mail_seq": r.mail_seq, "mail_group": code_name(r.mail_group), "to_addr": r.to_addr,
                     "subject": r.subject, "last_error": r.last_error, "try_count": r.try_count, "at": r.queued_at},
                    grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.queued_at)
    for k, v in counts.items():
        sec.set(k, v)
    return sec


def _keys(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(KEY_FIELDS)
    today = w.until.date()
    q = select(IfAccount).where(IfAccount.use_yn == True, IfAccount.valid_to.is_not(None),  # noqa: E712
                                IfAccount.valid_to >= today, IfAccount.valid_to <= today + timedelta(days=KEY_DAYS))
    for a in s.scalars(q):
        sec.add({"account_id": a.account_id, "direction": code_name(a.direction), "valid_to": a.valid_to,
                 "days_left": (a.valid_to - today).days},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=datetime.combine(a.valid_to, datetime.min.time()))
    sec.set("expiring", len(sec.lists["items"]))
    return sec


@if_endpoint("IF-AI-01", "/mes/ai/ops-summary", method="GET")
def ops_summary(req: InboundRequest) -> InboundData:
    w = ai.parse_window(req.query)
    s = req.session
    data = ai.envelope(SYSTEM, w, {
        "if_queue": _if_queue(s, w),
        "if_log": _if_log(s, w),
        "jobs": _jobs(s, w),
        "logins": _logins(s, w),
        "access": _access(s, w),
        "mail": _mail(s, w),
        "keys": _keys(s, w),
    })
    return InboundData(data, if_key=f"{ai.iso(w.since)}~{ai.iso(w.until)}")


# ================================================================ IF-AI-02 계정 상태

ACCOUNT_FIELDS = ai.kinds(
    ident=["emp_no", "user_id"],
    ops=["worker_exists", "exists", "status", "status_raw", "locked_at", "fail_count", "last_login_at", "pw_changed_at",
         "pw_expires_at", "mfa_target", "groups", "external", "pop_pin"])


def _user_of(s: Session, emp_no: str) -> tuple[MdWorker | None, SyUser | None]:
    """사번 → 작업자와 그 관리 화면 계정(지워지지 않은 것). POP만 쓰는 작업자는 계정이 없다."""
    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).first()
    if w is None:
        return None, None
    u = s.scalars(select(SyUser).where(SyUser.worker_seq == w.worker_seq, SyUser.is_deleted == False)  # noqa: E712
                  .order_by(SyUser.user_seq)).first()
    return w, u


@if_endpoint("IF-AI-02", "/mes/ai/accounts/{emp_no}", method="GET")
def account_status(req: InboundRequest) -> InboundData:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    req_emp_no = req.query.get("req_emp_no")
    ai.check_target(emp_no, req_emp_no)
    w, u = _user_of(s, emp_no)
    data: dict = {"emp_no": emp_no, "worker_exists": w is not None, "exists": u is not None}
    if u is None:
        data.update(user_id=None, status=ai.STATUS_NONE, status_raw=None)
    else:
        p = login_policy(s)
        raw = code_name(u.user_status) if u.user_status else None
        groups = list(s.scalars(select(SyUserGroup.group_name)
                                .join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
                                .where(SyUserGroupMember.worker_seq == u.worker_seq).order_by(SyUserGroup.group_name)))
        pin = s.get(SyWorkerPin, u.worker_seq) if u.worker_seq else None
        data.update(
            user_id=u.user_id, status=ai.common_status(raw), status_raw=raw,
            locked_at=_locked_at(s, u.user_seq) if raw == "잠김" else None, fail_count=u.fail_count,
            last_login_at=u.last_login_at, pw_changed_at=u.pw_changed_at,
            pw_expires_at=(u.pw_changed_at + timedelta(days=int(p.pw_valid_days)))
            if (u.pw_changed_at and p.pw_valid_days) else None,
            mfa_target=False, groups=groups,  # MES에는 2단계 인증이 없다
            external=bool(w is not None and w.emp_kind and code_name(w.emp_kind) == "외부사원"),
            pop_pin={"locked": bool(pin is not None and pin.locked_at is not None),
                     "fail_count": int(pin.fail_count) if pin is not None else 0})
    # 기록의 연동 키에 요청자 사번을 남긴다(02 2.3절)
    return InboundData(ai.record_response(SYSTEM, data, ACCOUNT_FIELDS), if_key=f"{emp_no}:{req_emp_no}")


# ================================================================ IF-AI-04 퇴직자 계정 상태

@if_endpoint("IF-AI-04", "/mes/ai/accounts/retired")
def retired_accounts(req: InboundRequest) -> InboundData:
    """사번 목록(1~200)의 관리 화면 계정 상태. 이름·부서·그룹 등은 싣지 않는다. 퇴직 여부는 따지지 않는다(허브가 ERP 원본으로 정한다)."""
    emp_nos = ai.parse_emp_nos(req.payload)
    items = []
    for no in emp_nos:
        _w, u = _user_of(req.session, no)
        items.append(ai.retired_item(no, exists=u is not None,
                                     raw_status=code_name(u.user_status) if u is not None and u.user_status else None,
                                     last_login_at=u.last_login_at if u is not None else None))
    return InboundData({"items": items}, if_key=f"{len(items)}명")


# ================================================================ IF-AI-09 문서 목록

DOC_KINDS = ("workorder", "result")


@if_endpoint("IF-AI-09", "/mes/ai/docs")
def docs(req: InboundRequest) -> InboundData:
    """시스템 간 문서 대사용 목록(AI 28 1.1절). 문서 번호·상태·순번·기준 시각만 싣는다.

    - `workorder`: 받은 작업지시(`wo_workorder`). key = ERP 작업지시번호, seq = 마지막으로 받은 통지 순번, at = 처음 받은 시각.
    - `result`: ERP로 보낸 실적. 종료·자동·강제·추가는 `_send_close`가 IF-MES-03을 쌓으며 `pp_result.seq_no`를 1 이상으로 만들고
      (`outbound.enqueue_result`), 정정·취소는 순번만 올린다. 그래서 `seq_no >= 1`이면 보낸 실적이다(`seq_no` 0은 아직 안 보냄·작업중).
      key = 실적번호, at = 종료 시각.
    """
    q = ai.parse_doc_query(req.payload, DOC_KINDS)
    s = req.session
    if q.kind == "workorder":
        key_c, at_c = WoWorkorder.erp_wo_no, WoWorkorder.first_recv_at
        sel = select(WoWorkorder.erp_wo_no, WoWorkorder.status, WoWorkorder.last_seq_no, WoWorkorder.first_recv_at)
    else:
        key_c, at_c = PpResult.result_no, PpResult.end_at
        sel = select(PpResult.result_no, PpResult.status, PpResult.seq_no, PpResult.end_at).where(PpResult.seq_no >= 1)
    shape = lambda r: (r[0], code_name(r[1]) if r[1] else None, r[2], r[3])  # noqa: E731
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
    return InboundData(ai.doc_response(rows, truncated=truncated),
                       if_key=f"{q.kind}:{'키 ' + str(len(q.keys)) if q.keys is not None else ai.iso(q.since) + '~' + ai.iso(q.until)}")


# ================================================================ IF-AI-11 잠금 해제, IF-AI-12 비밀번호 재설정

def _approval_key(p) -> str | None:
    return str(p.get("approval_no"))[:100] if isinstance(p, dict) and p.get("approval_no") else None


def _target(s: Session, emp_no: str, what: str) -> tuple[MdWorker | None, SyUser | None]:
    w, u = _user_of(s, emp_no)
    if u is not None and _is_admin(s, u):
        raise Conflict(f"관리자 계정은 연동으로 {what}할 수 없습니다(사람 절차로만).", code="not_allowed")
    return w, u


def _unlocked_status(u: SyUser) -> str:
    """잠기기 전 상태: 사용기간 끝이 있으면 기간사용, 없으면 영구사용(AI 02 2.4절)."""
    return "기간사용" if u.use_to else "영구사용"


@if_endpoint("IF-AI-11", "/mes/ai/accounts/{emp_no}/unlock", key_of=_approval_key)
def unlock(req: InboundRequest) -> InboundData:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    _w, u = _target(s, emp_no, "잠금 해제")
    raw = code_name(u.user_status) if u is not None and u.user_status else None
    if u is None or raw != "잠김":
        raise Conflict(f"잠긴 계정이 아닙니다(상태 {ai.common_status(raw)}).", code="not_locked",
                       status_now=ai.common_status(raw))
    was = u.fail_count
    u.user_status = code("1501", _unlocked_status(u), session=s)
    u.fail_count = 0
    new = code_name(u.user_status)
    # 행위자: 변경 이력은 수신 장식자의 맥락(`연동:hubx-to-mes`), 계정 변경 기록은 세부에 승인 번호·승인자
    account_log(s, "상태변경", "사용자", u.user_seq,
                {"user_id": u.user_id, "user_status": [raw, new], "fail_count": [was, 0], "reason": "허브 승인 잠금 해제",
                 **a.detail(req.account_id)})
    # 데이터 변경 이력(행위자는 수신 맥락의 `연동:hubx-to-mes`). `sy_user`는 자동 기록 대상이 아니라 직접 남긴다
    log_change("sy_user", u.user_seq, "수정", {"user_status": [raw, new], "fail_count": [was, 0]}, session=s)
    return InboundData({"result": "ok", "status_before": ai.common_status(raw), "status_after": ai.common_status(new),
                        "status_before_raw": raw, "status_after_raw": new}, if_key=a.approval_no)


@if_endpoint("IF-AI-12", "/mes/ai/accounts/{emp_no}/password-reset", key_of=_approval_key)
def password_reset(req: InboundRequest) -> InboundData:
    """기존 초기화(01-07 [초기화], 규칙 `SY-PW-RESET`)와 같은 처리로 본인 메일에 임시 비밀번호를 보낸다. 잠겼으면 함께 푼다.
    비밀번호는 응답·연동 기록·계정 변경 기록 어디에도 없다(메일 본문에만)."""
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    w, u = _target(s, emp_no, "비밀번호를 재설정")
    raw = code_name(u.user_status) if u is not None and u.user_status else None
    status = ai.common_status(raw)
    if status not in (ai.STATUS_ACTIVE, ai.STATUS_LOCKED) or not u.can_login:
        raise Conflict(f"비밀번호를 재설정할 수 없는 상태입니다({status}).", code="not_allowed", status_now=status)
    if is_retired(w):
        raise Conflict("퇴직자는 비밀번호를 재설정할 수 없습니다.", code="not_allowed", status_now=status)
    to = w.email if w is not None else None
    if not to:
        raise Invalid("임시 비밀번호를 보낼 메일 주소가 없습니다.", code="메일없음")
    u.fail_count = 0
    u.user_status = code("1501", _unlocked_status(u), session=s)
    pw = issue_temp_password(s, u)  # set_password가 `비밀번호변경` 기록(유형만)과 세션 끊기를 한다
    new = code_name(u.user_status)
    account_log(s, "초기화", "사용자", u.user_seq,
                {"user_id": u.user_id, "user_status": [raw, new], "fail_count": 0, "method": "임시비밀번호",
                 **a.detail(req.account_id)})
    log_change("sy_user", u.user_seq, "수정", {"user_status": [raw, new], "fail_count": [None, 0], "pw_type": "임시"}, session=s)
    if not deliver_temp_password(s, u, pw, to, "SY-PW-RESET"):  # 못 보내면 되돌린다(아무도 모르는 비밀번호를 남기지 않는다)
        from ...ifm.services import IfReject

        raise IfReject(502, "mail_failed", "임시 비밀번호 메일을 보내지 못했습니다.")
    return InboundData({"result": "ok", "method": "임시비밀번호", "mailed_to": ai.mask_email(to),
                        "status_before": status, "status_after": ai.common_status(new)}, if_key=a.approval_no)
