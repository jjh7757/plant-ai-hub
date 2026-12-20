"""AI 허브가 부르는 그룹웨어 인터페이스(AI 02 2절, 연동 계약 4.4절).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-01 운영 요약 | `GET /if/v1/gw/ai/ops-summary?since=&until=` | `hub-to-gw` |
| IF-AI-02 계정 상태 | `GET /if/v1/gw/ai/accounts/{emp_no}?req_emp_no=` | `hub-to-gw` |
| IF-AI-04 퇴직자 계정 상태 | `POST /if/v1/gw/ai/accounts/retired` (본문 `{"emp_nos": [...]}` 1~200개) | `hub-to-gw` |
| IF-AI-11 잠금 해제 | `POST /if/v1/gw/ai/accounts/{emp_no}/unlock` | `hubx-to-gw` |
| IF-AI-12 비밀번호 재설정(설정 링크) | `POST /if/v1/gw/ai/accounts/{emp_no}/password-reset` | `hubx-to-gw` |

그룹웨어에는 IF-AI-03(사원 목록)이 없다(사원은 ERP에서 온다).

수신 순서(서명 v2·허용 인터페이스 403·같은 요청 ID 409·연동 기록)는 그룹웨어 자체 장식자(`ifm/inbound.py`)가 한다.
조회와 계정 조치는 **동기**(`sync=True`)다. 응답 본문은 자료 그대로(연동 계약 6절 "응답"의 예외)이고, 응답 모양과 등급 규칙
(통제기술은 건수만, 대외비는 자유글을 비움)은 공용 `integration/ai_read.py`가 만든다.

- 비밀번호 해시·세션·인증번호·연동 키는 어느 칸에도 없다(칸을 정의하지 않으면 공용이 거절한다).
- IF-AI-12는 **임시 비밀번호가 아니라 설정 링크**를 본인 메일로 보낸다. 그룹웨어의 임시 비밀번호 발급(`issue_temp_password`)은 메일로
  가지 않고 발급자 화면에만 나오기 때문이다. 링크·토큰은 응답·계정 변경 기록·연동 기록 어디에도 없다(메일 본문에만).
- 계정 조치는 관리자(`gwadmin`·`is_super`·시스템 계정·관리자 그룹 구성원)를 다루지 않는다(409 `not_allowed`).
- 그룹웨어의 계정 변경 기록에는 행위자 글 칸이 없어 세부(`detail`)에 `연동:hubx-to-gw(승인 …)`와 승인자 사번을 남긴다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import context as ctxmod
from plant_common.errors import Conflict, Invalid
from plant_common.integration import ai_read as ai
from plant_common.mail import mask_email

from ....db import Base
from gw.core import InboundRequest, SyncResult, if_endpoint
from ...ifm.models import IfAccount, IfKeyHistory, IfLog, IfOutbox
from ...nt.models import NtMail
from ...og.models import OgEmp
from ..admin_services import is_retired
from ..login import mfa_required, send_setup_link
from ..models import (
    SyAccountChangeLog, SyAttachFile, SyAttachGroup, SyAttachViewLog, SyJob, SyJobRun, SyLoginLog, SyUser, SyUserGroup,
    SyUserGroupMember,
)
from ..services import account_log, code, code_name, grade_level, login_policy

SYSTEM = "gw"
STALE_WAIT = timedelta(hours=24)  # 이보다 오래 대기 중인 건을 목록에 싣는다
KEY_DAYS = 30  # 이 날수 안에 끝나는 연동 계정
ADMIN_GROUPS = ("APPRADMIN", "SYSADMIN", "AUDIT")  # 관리자 그룹(3.5절). GENERAL을 뺀 시스템 그룹 셋
ORIGIN_LEVEL = {"자사": ai.ORIGIN_OWN, "발주처 제공": ai.ORIGIN_CLIENT, "라이선서 제공": ai.ORIGIN_LICENSOR}


def _grade(cd: str | None, s: Session) -> int | None:
    """등급 코드(1508) → 수준 정수. 읽지 못하면 `None`(공용이 대외비로 본다)."""
    if not cd:
        return None
    try:
        return grade_level(cd, session=s) or None
    except Exception:  # noqa: BLE001 - 등급 코드가 아니면 닫힌 쪽으로
        return None


def _origin(cd: str | None) -> int | None:
    """출처 코드(1509) → 1~3. 모르면 `None`(허브가 발주처 제공으로 본다)."""
    return ORIGIN_LEVEL.get(code_name(cd)) if cd else None


# ================================================================ IF-AI-01 운영 요약

QUEUE_FIELDS = ai.kinds(free=["last_error", "hold_reason"],
                        ops=["outbox_seq", "if_no", "direction", "peer_system", "if_key", "state", "try_count",
                             "created_at", "last_try_at"])
LOG_FIELDS = ai.kinds(free=["detail"], ops=["log_seq", "direction", "if_no", "peer_system", "account_id", "if_key",
                                            "http_status", "client_ip", "at"])
JOB_FIELDS = ai.kinds(free=["message"], ops=["run_seq", "job_code", "job_name", "started_at", "result"])
LOGIN_FIELDS = ai.kinds(ident=["user_id"],
                        ops=["kind", "at", "client_ip", "mfa", "result", "count", "last_at", "fail_count", "locked_at"])
ACCESS_FIELDS = ai.kinds(ident=["user_id"], free=["deny_reason"],
                         ops=["view_seq", "owner_doc", "attach_group_seq", "serl", "result", "client_ip", "at"])
MAIL_FIELDS = ai.kinds(ident=["to_addr"], free=["subject", "last_error"],
                       ops=["mail_seq", "mail_group", "status", "try_count", "queued_at"])
KEY_FIELDS = ai.kinds(ops=["account_id", "peer_system", "direction", "key_status", "valid_to", "days_left", "last_op",
                           "last_op_at"])


def _peer(if_no: str) -> str | None:
    from ....system import peer_of_if

    try:
        return peer_of_if(if_no)
    except ValueError:
        return None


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
    return _origin(s.execute(select(t.c.data_origin).where(pk[0] == src_seq)).scalar())


def _if_queue(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(QUEUE_FIELDS)
    names = ("대기", "처리중", "실패", "보류")
    by_state = {n: 0 for n in names}
    st = {code("1514", n, session=s): n for n in names}
    for state_cd, n in s.execute(select(IfOutbox.state, func.count()).where(IfOutbox.state.in_(list(st)))
                                 .group_by(IfOutbox.state)):
        by_state[st[state_cd]] = int(n)
    sec.set("by_state", by_state)
    rows = list(s.scalars(select(IfOutbox).where(IfOutbox.state.in_([code("1514", "실패", session=s),
                                                                    code("1514", "보류", session=s)]))))
    rows += list(s.scalars(select(IfOutbox).where(IfOutbox.state == code("1514", "대기", session=s),
                                                  IfOutbox.created_at < w.until - STALE_WAIT)))
    sec.set("stale_waiting", sum(1 for r in rows if code_name(r.state) == "대기"))
    for r in rows:
        at = r.last_try_at or r.created_at
        sec.add({"outbox_seq": r.outbox_seq, "if_no": r.if_no, "direction": code_name(r.direction),
                 "peer_system": _peer(r.if_no), "if_key": r.if_key, "state": code_name(r.state),
                 "try_count": r.try_count, "last_error": r.last_error, "hold_reason": r.hold_reason,
                 "created_at": r.created_at, "last_try_at": r.last_try_at},
                grade=_grade(r.sec_grade, s), origin=_origin_of(s, r.src_table, r.src_seq), at=at)
    return sec


def _if_log(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOG_FIELDS)
    by_result = {"성공": 0, "4xx": 0, "401": 0, "5xx": 0, "기타": 0}  # 4xx는 401을 뺀 것, 기타는 상태 없음(연결 오류 등)
    biz = 0
    for r in s.scalars(select(IfLog).where(IfLog.started_at >= w.since, IfLog.started_at <= w.until)):
        h = r.http_status
        k = ("성공" if h and 200 <= h < 300 else "401" if h == 401 else "4xx" if h and 400 <= h < 500
             else "5xx" if h and h >= 500 else "기타")
        by_result[k] += 1
        biz += not (r.if_no or "").startswith("IF-AI-")  # 업무 연동 수: IF-AI 행(허브 조회)을 뺀다
        if k in ("401", "5xx"):
            sec.add({"log_seq": r.log_seq, "direction": code_name(r.direction), "if_no": r.if_no,
                     "peer_system": _peer(r.if_no), "account_id": r.account_id, "if_key": r.if_key, "http_status": h,
                     "detail": r.gw_detail or r.agent_detail, "client_ip": r.client_ip, "at": r.started_at},
                    # 기록 본문이 요약이면(대외비 이상) 자유글을 비운다. 그 밖은 운영 기록(사내·자사)
                    grade=ai.GRADE_SECRET if r.body_is_summary else ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN,
                    at=r.started_at)
    sec.set("by_result", by_result)
    sec.set("total", sum(by_result.values()))
    sec.set("biz_total", biz)
    return sec


def _run_result(r: SyJobRun) -> str:
    vals = {code_name(r.agent_result) if r.agent_result else None, code_name(r.gw_result) if r.gw_result else None}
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
                 "result": res, "message": r.gw_detail or r.agent_detail},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.started_at)
    sec.set("failed", failed)
    sec.set("warned", warned)
    return sec


def _locked_at(s: Session, user_seq: int) -> datetime | None:
    """잠긴 시각: 그 사용자의 마지막 `상태변경` 기록 중 잠김으로 바뀐 것."""
    q = (select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "사용자",
                                          SyAccountChangeLog.target_seq == user_seq,
                                          SyAccountChangeLog.work_kind == code("1506", "상태변경", session=s))
         .order_by(SyAccountChangeLog.work_at.desc(), SyAccountChangeLog.log_seq.desc()))
    for lg in s.scalars(q.limit(20)):
        try:
            to = (json.loads(lg.detail).get("user_status") or [None, None])[1]
        except (ValueError, TypeError, IndexError, AttributeError):
            continue
        if to == "잠김":
            return lg.work_at
    return None


def _admin_user_seqs(s: Session) -> set[int]:
    q = (select(SyUserGroupMember.user_seq).join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(SyUserGroup.group_cd.in_(ADMIN_GROUPS)))
    ids = set(s.scalars(q))
    ids |= set(s.scalars(select(SyUser.user_seq).where((SyUser.is_super == True) | (SyUser.is_system == True))))  # noqa: E712
    return ids


def _logins(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOGIN_FIELDS, lists=("items", "fail_top", "locked"))
    sec.set("mfa_supported", True)
    ok = code("1503", "성공", session=s)
    mfa_fail = code("1503", "2단계인증실패", session=s)
    admins = _admin_user_seqs(s)
    users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser))}
    rows = list(s.scalars(select(SyLoginLog).where(SyLoginLog.login_at >= w.since, SyLoginLog.login_at <= w.until)))
    fails: dict[str, list[datetime]] = {}
    n_fail = n_mfa_fail = n_admin = 0
    for r in rows:
        # 없는 사용자는 입력값을 싣지 않는다(아이디 칸에 비밀번호를 잘못 넣은 경우가 있다)
        uid = users.get(r.user_seq) if r.user_seq else None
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
    locked = list(s.scalars(select(SyUser).where(SyUser.user_status == code("1501", "잠김", session=s))))
    for u in locked:
        la = _locked_at(s, u.user_seq)
        sec.add({"user_id": u.user_id, "fail_count": u.fail_count, "locked_at": la}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="locked", at=la)
    sec.set("failed_logins", n_fail)
    sec.set("mfa_failed", n_mfa_fail)
    sec.set("admin_logins", n_admin)
    sec.set("locked_accounts", len(locked))
    return sec


def _access(s: Session, w: ai.Window) -> ai.Section:
    """첨부 열람 기록: 거부 건수와 항목. 통제기술은 따로 센다(`grade4_denied`, `grade4_downloaded`=내려받기·화면보기 성공).
    출처는 첨부 표(`sy_attach_file`)와 조인한다. 조인이 안 되면 비운다."""
    sec = ai.Section(ACCESS_FIELDS, grade4_keys=("grade4_denied", "grade4_downloaded"))
    denied_cd = code("1513", "거부", session=s)
    success = {code("1513", n, session=s) for n in ("내려받기", "화면보기")}
    users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser))}
    q = (select(SyAttachViewLog, SyAttachFile.data_origin, SyAttachGroup.owner_doc)
         .outerjoin(SyAttachFile, (SyAttachFile.attach_group_seq == SyAttachViewLog.attach_group_seq)
                    & (SyAttachFile.serl == SyAttachViewLog.serl))
         .outerjoin(SyAttachGroup, SyAttachGroup.attach_group_seq == SyAttachViewLog.attach_group_seq)
         .where(SyAttachViewLog.viewed_at >= w.since, SyAttachViewLog.viewed_at <= w.until))
    n_denied = 0
    for v, origin_cd, owner_doc in s.execute(q):
        g = _grade(v.sec_grade, s)
        if v.result in success:
            if g == ai.GRADE_CONTROLLED:
                sec.count("grade4_downloaded")
            continue
        if v.result != denied_cd:
            continue
        n_denied += 1
        sec.add({"view_seq": v.view_seq, "owner_doc": owner_doc, "attach_group_seq": v.attach_group_seq, "serl": v.serl,
                 "user_id": users.get(v.user_seq), "result": "거부", "client_ip": v.client_ip,
                 "deny_reason": v.deny_reason, "at": v.viewed_at},
                grade=g, origin=_origin(origin_cd), at=v.viewed_at, grade4_key="grade4_denied")
    sec.set("denied", n_denied)
    return sec


def _mail(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(MAIL_FIELDS)
    st = {n: code("1524", n, session=s) for n in ("발송", "실패", "기록만")}
    counts = {n: 0 for n in st}
    rows = s.scalars(select(NtMail).where(NtMail.queued_at >= w.since, NtMail.queued_at <= w.until))
    for m in rows:
        for n, cd in st.items():
            if m.status == cd:
                counts[n] += 1
        if m.status == st["실패"]:
            sec.add({"mail_seq": m.mail_seq, "mail_group": code_name(m.mail_group), "to_addr": m.to_addr,
                     "subject": m.subject, "status": "실패", "try_count": m.try_count, "last_error": m.last_error,
                     "queued_at": m.queued_at}, grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=m.queued_at)
    sec.set("sent", counts["발송"])
    sec.set("failed", counts["실패"])
    sec.set("log_only", counts["기록만"])
    return sec


def _keys(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(KEY_FIELDS)
    today = w.until.date()
    q = select(IfAccount).where(IfAccount.use_yn == True, IfAccount.valid_to >= today,  # noqa: E712
                                IfAccount.valid_to <= today + timedelta(days=KEY_DAYS))
    for a in s.scalars(q):
        last = s.scalars(select(IfKeyHistory).where(IfKeyHistory.acct_seq == a.acct_seq)
                         .order_by(IfKeyHistory.op_at.desc(), IfKeyHistory.hist_seq.desc())).first()
        sec.add({"account_id": a.account_id, "peer_system": code_name(a.peer_system), "direction": code_name(a.direction),
                 "key_status": a.key_status, "valid_to": a.valid_to, "days_left": (a.valid_to - today).days,
                 "last_op": code_name(last.op_kind) if last else None, "last_op_at": last.op_at if last else None},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=datetime.combine(a.valid_to, datetime.min.time()))
    sec.set("expiring", len(sec.lists["items"]))
    return sec


@if_endpoint("IF-AI-01", "/gw/ai/ops-summary", method="GET", sync=True)
def ops_summary(req: InboundRequest) -> SyncResult:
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
    return SyncResult(body=data, if_key=f"{ai.iso(w.since)}~{ai.iso(w.until)}")


# ================================================================ IF-AI-02 계정 상태

ACCOUNT_FIELDS = ai.kinds(
    ident=["emp_no", "user_id"],
    ops=["employee_exists", "exists", "status", "status_raw", "locked_at", "fail_count", "last_login_at", "pw_changed_at",
         "pw_expires_at", "mfa_target", "groups", "external"])


def _user_of(s: Session, emp_no: str) -> tuple[OgEmp | None, SyUser | None]:
    emp = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).first()
    if emp is None:
        return None, None
    return emp, s.scalars(select(SyUser).where(SyUser.emp_seq == emp.emp_seq)).first()


@if_endpoint("IF-AI-02", "/gw/ai/accounts/{emp_no}", method="GET", sync=True)
def account_status(req: InboundRequest) -> SyncResult:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    req_emp_no = req.query.get("req_emp_no")
    ai.check_target(emp_no, req_emp_no)
    emp, u = _user_of(s, emp_no)
    data: dict = {"emp_no": emp_no, "employee_exists": emp is not None, "exists": u is not None}
    if u is None:
        data.update(user_id=None, status=ai.STATUS_NONE, status_raw=None)
    else:
        p = login_policy(s)
        raw = code_name(u.user_status) if u.user_status else None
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
            external=bool(emp is not None and emp.emp_kind and code_name(emp.emp_kind) == "외부사원"))
    # 기록의 연동 키에 요청자 사번을 남긴다(02 2.3절)
    return SyncResult(body=ai.record_response(SYSTEM, data, ACCOUNT_FIELDS), if_key=f"{emp_no}:{req_emp_no}")


# ================================================================ IF-AI-04 퇴직자 계정 상태

@if_endpoint("IF-AI-04", "/gw/ai/accounts/retired", sync=True)
def retired_accounts(req: InboundRequest) -> SyncResult:
    """사번 목록(1~200)의 계정 상태. 이름·부서·그룹 등은 싣지 않는다. 퇴직 여부는 따지지 않는다(허브가 ERP 원본으로 정한다)."""
    emp_nos = ai.parse_emp_nos(req.payload)
    items = []
    for no in emp_nos:
        _emp, u = _user_of(req.session, no)
        items.append(ai.retired_item(no, exists=u is not None,
                                     raw_status=code_name(u.user_status) if u is not None and u.user_status else None,
                                     last_login_at=u.last_login_at if u is not None else None))
    return SyncResult(body={"items": items}, if_key=f"{len(items)}명")


# ================================================================ IF-AI-11 잠금 해제, IF-AI-12 비밀번호 재설정(설정 링크)

def _approval_key(p) -> str | None:
    return str(p.get("approval_no"))[:100] if isinstance(p, dict) and p.get("approval_no") else None


def _is_admin(s: Session, u: SyUser) -> bool:
    return bool(u.is_super or u.is_system or u.user_id == "gwadmin" or u.user_seq in _admin_user_seqs(s))


def _target(s: Session, emp_no: str, what: str) -> tuple[OgEmp | None, SyUser | None]:
    emp, u = _user_of(s, emp_no)
    if u is not None and _is_admin(s, u):
        raise Conflict(f"관리자 계정은 연동으로 {what}할 수 없습니다(사람 절차로만).", code="not_allowed")
    return emp, u


def _unlocked_name(u: SyUser) -> str:
    """잠기기 전 상태: 사용기간 끝이 있으면 기간사용, 없으면 영구사용(AI 02 2.4절)."""
    return "기간사용" if u.use_to else "영구사용"


@if_endpoint("IF-AI-11", "/gw/ai/accounts/{emp_no}/unlock", sync=True, key_of=_approval_key)
def unlock(req: InboundRequest) -> SyncResult:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    _emp, u = _target(s, emp_no, "잠금 해제")
    raw = code_name(u.user_status) if u is not None and u.user_status else None
    if u is None or raw != "잠김":
        raise Conflict(f"잠긴 계정이 아닙니다(상태 {ai.common_status(raw)}).", code="not_locked",
                       status_now=ai.common_status(raw))
    was = u.fail_count
    new = _unlocked_name(u)
    u.user_status = code("1501", new, session=s)
    u.prev_status = None
    u.fail_count = 0
    s.flush()
    # 계정 변경 기록에는 행위자 글 칸이 없어 세부에 승인 번호·승인자를 남긴다(행위자 사용자 번호는 비어 있다 = 시스템)
    account_log(s, "상태변경", u.user_seq, {"user_status": [raw, new], "fail_count": [was, 0], **a.detail(req.account_id)})
    return SyncResult(body={"result": "ok", "status_before": ai.common_status(raw), "status_after": ai.common_status(new),
                            "status_before_raw": raw, "status_after_raw": new}, if_key=a.approval_no)


@if_endpoint("IF-AI-12", "/gw/ai/accounts/{emp_no}/password-reset", sync=True, key_of=_approval_key)
def password_reset(req: InboundRequest) -> SyncResult:
    """기존 설정 링크 발송(`send_setup_link`, 계정 변경 기록 `설정링크발송`)으로 본인 메일에 일회용 링크를 보낸다.
    잠겼으면 함께 푼다. 링크·토큰은 응답·연동 기록·계정 변경 기록 어디에도 없다(메일 본문에만)."""
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    emp, u = _target(s, emp_no, "비밀번호를 재설정")
    raw = code_name(u.user_status) if u is not None and u.user_status else None
    status = ai.common_status(raw)
    if status not in (ai.STATUS_ACTIVE, ai.STATUS_LOCKED):
        raise Conflict(f"비밀번호를 재설정할 수 없는 상태입니다({status}).", code="not_allowed", status_now=status)
    if not u.can_login or is_retired(emp):
        raise Conflict("비밀번호를 재설정할 수 없는 계정입니다.", code="not_allowed", status_now=status)
    to = (emp.email or "").strip() if emp is not None else ""
    if not to:
        raise Invalid("설정 링크를 보낼 메일 주소가 없습니다.", code="메일없음")
    if status == ai.STATUS_LOCKED:  # 설정 링크로 새 비밀번호를 정하기 전에도 풀어 둔다
        new = _unlocked_name(u)
        was = u.fail_count
        u.user_status, u.prev_status, u.fail_count = code("1501", new, session=s), None, 0
        s.flush()
        account_log(s, "상태변경", u.user_seq, {"user_status": [raw, new], "fail_count": [was, 0], **a.detail(req.account_id)})
    purpose = "첫설정" if code_name(u.pw_type) == "미설정" else "초기화"
    send_setup_link(s, u, to, purpose=purpose, request_ip=ctxmod.current().client_ip or "", extra=a.detail(req.account_id))
    return SyncResult(body={"result": "ok", "method": "설정링크", "mailed_to": mask_email(to),
                            "status_before": status, "status_after": ai.STATUS_ACTIVE}, if_key=a.approval_no)
