"""AI 허브가 부르는 PMS 인터페이스(AI 02 2절, 연동 계약 4.4절). PMS에는 IF-AI-03(사원 목록)이 없다.

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-01 운영 요약 | `GET /if/v1/pms/ai/ops-summary?since=&until=` | `hub-to-pms` |
| IF-AI-02 계정 상태 | `GET /if/v1/pms/ai/accounts/{emp_no}?req_emp_no=` | `hub-to-pms` |
| IF-AI-04 퇴직자 계정 상태 | `POST /if/v1/pms/ai/accounts/retired` (본문 `{"emp_nos": [...]}` 1~200개) | `hub-to-pms` |
| IF-AI-11 잠금 해제 | `POST /if/v1/pms/ai/accounts/{emp_no}/unlock` | `hubx-to-pms` |
| IF-AI-12 비밀번호 재설정 | `POST /if/v1/pms/ai/accounts/{emp_no}/password-reset` | `hubx-to-pms` |

서명 v2·허용 인터페이스(다른 계정은 403)·같은 요청 ID(409)·연동 기록은 공용 수신 장식자가 한다. 응답 모양과 등급 규칙
(통제기술은 건수만, 대외비는 자유글을 비움)은 공용 `integration/ai_read.py`가 만든다.

- PMS의 등급·출처는 코드(1008·1009)다. 수준 정수로 바꿔 넘긴다(`grade_level`, `_origin_level`).
- `access` 구역: 엑셀 내보내기의 거부는 `sy_download_log`(결과 `거부`, 사유는 `deny_reason`)에서, 대외비 이상 파일 내려받기
  (성공만 기록)는 `dv_download_log`에서 센다. 통제기술은 `grade4_denied`·`grade4_downloaded`로 따로 센다.
  엑셀 내보내기 기록은 출처 칸이 없어 `pjt_list`의 프로젝트(`pj_project.data_origin_cd`)와 조인해 채운다(여럿이면 더 엄격한 쪽).
- 계정 조치(11·12)는 관리자(SYSADMIN 그룹, 사용자구분 `시스템`)를 다루지 않는다(409 `not_allowed`).
- 비밀번호 해시·세션·인증번호·연동 키는 어느 칸에도 없다. 비밀번호는 메일 본문에만 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid
from plant_common.integration import ai_read as ai
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ....db import Base
from ...gr.models import DvDownloadLog
from ...pj.models import PjProject
from ..login import mfa_required
from ..models import (
    IfAccount, IfLog, IfOutbox, NtItem, NtMail, NtRule, SyAuditLog, SyDownloadLog, SyJob, SyJobRun, SyLoginLog, SyRoleGroup,
    SyRoleGroupMember, SyUser,
)
from ..org_sync import send_temp_password
from ..services import audit, config, config_list, end_sessions, grade_level, groups_of

SYSTEM = "pms"
STALE_WAIT = timedelta(hours=24)  # 이보다 오래 대기 중인 건을 목록에 싣는다
KEY_DAYS = 30  # 이 날수 안에 끝나는 연동 계정
ADMIN_GROUP = "SYSADMIN"
_ORIGIN_LEVEL = {"자사": 1, "발주처 제공": 2, "라이선서 제공": 3}


def _origin_level(origin_cd: str | None) -> int | None:
    """자료출처 코드(1009) → 출처 정수(1 자사, 2 발주처 제공, 3 라이선서 제공). 모르면 `None`."""
    if not origin_cd:
        return None
    try:
        return _ORIGIN_LEVEL.get(code_name(origin_cd))
    except Exception:  # noqa: BLE001  코드를 못 읽으면 비워 둔다(허브가 닫힌 쪽으로 본다)
        return None


def _peer_of(if_no: str) -> str | None:
    from ....system import peer_of_if  # noqa: PLC0415

    try:
        return peer_of_if(if_no)
    except ValueError:
        return None


# ================================================================ IF-AI-01 운영 요약

QUEUE_FIELDS = ai.kinds(free=["last_error", "hold_reason"],
                        ops=["outbox_seq", "if_no", "direction", "peer_system", "if_key", "state", "try_count",
                             "created_at", "last_try_at"])
LOG_FIELDS = ai.kinds(free=["detail"], ops=["log_seq", "direction", "if_no", "peer_system", "account_id", "if_key",
                                            "http_status", "client_ip", "at"])
JOB_FIELDS = ai.kinds(free=["message"], ops=["run_seq", "job_code", "job_name", "started_at", "result"])
LOGIN_FIELDS = ai.kinds(ident=["user_id"],
                        ops=["kind", "at", "client_ip", "mfa", "result", "count", "last_at", "fail_count", "locked_at"])
ACCESS_FIELDS = ai.kinds(ident=["user_id"], free=["reason"],
                         ops=["source", "ref_kind", "ref_no", "client_ip", "result", "at"])
MAIL_FIELDS = ai.kinds(ident=["to_addr"], free=["subject", "error"], ops=["mail_seq", "rule_cd", "at"])
KEY_FIELDS = ai.kinds(ops=["account_id", "peer_system", "direction", "valid_to", "days_left"])


def _origin_of(s: Session, src_table: str | None, src_seq: int | None) -> int | None:
    """대기열 건의 출처: 원천 표에 출처 칸(`data_origin`·`data_origin_cd`)이 있으면 그 행의 값. 조인이 안 되면 `None`."""
    if not src_table or src_seq is None:
        return None
    t = Base.metadata.tables.get(src_table)
    if t is None:
        return None
    col = t.c.get("data_origin") if "data_origin" in t.c else t.c.get("data_origin_cd") if "data_origin_cd" in t.c else None
    pk = list(t.primary_key.columns)
    if col is None or len(pk) != 1:
        return None
    return _origin_level(s.execute(select(col).where(pk[0] == src_seq)).scalar())


def _if_queue(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(QUEUE_FIELDS)
    names = ("대기", "처리중", "실패", "보류")
    by_state = {n: 0 for n in names}
    st = {code("1203", n, session=s): n for n in names}
    for state_cd, n in s.execute(select(IfOutbox.state_cd, func.count()).where(IfOutbox.state_cd.in_(list(st)))
                                 .group_by(IfOutbox.state_cd)):
        by_state[st[state_cd]] = int(n)
    sec.set("by_state", by_state)
    rows = list(s.scalars(select(IfOutbox).where(IfOutbox.state_cd.in_([code("1203", "실패", session=s),
                                                                        code("1203", "보류", session=s)]))))
    stale = list(s.scalars(select(IfOutbox).where(IfOutbox.state_cd == code("1203", "대기", session=s),
                                                  IfOutbox.created_at < w.until - STALE_WAIT)))
    sec.set("stale_waiting", len(stale))
    for r in rows + stale:
        at = r.last_try_at or r.created_at
        sec.add({"outbox_seq": r.outbox_seq, "if_no": r.if_no, "direction": code_name(r.direction_cd),
                 "peer_system": _peer_of(r.if_no), "if_key": r.if_key, "state": code_name(r.state_cd),
                 "try_count": r.try_count, "last_error": r.last_error, "hold_reason": r.hold_reason,
                 "created_at": r.created_at, "last_try_at": r.last_try_at},
                grade=grade_level(r.sec_grade_cd, session=s) or None, origin=_origin_of(s, r.src_table, r.src_seq), at=at)
    return sec


def _if_log(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOG_FIELDS)
    by_result = {"성공": 0, "4xx": 0, "401": 0, "5xx": 0, "기타": 0}  # 4xx는 401을 뺀 것, 기타는 상태 없음
    biz = 0
    for r in s.scalars(select(IfLog).where(IfLog.started_at >= w.since, IfLog.started_at <= w.until)):
        h = r.http_status
        k = ("성공" if h and 200 <= h < 300 else "401" if h == 401 else "4xx" if h and 400 <= h < 500
             else "5xx" if h and h >= 500 else "기타")
        by_result[k] += 1
        biz += not (r.if_no or "").startswith("IF-AI-")  # 업무 연동 수: IF-AI 행(허브 조회)을 뺀다
        if k in ("401", "5xx"):
            sec.add({"log_seq": r.log_seq, "direction": code_name(r.direction_cd), "if_no": r.if_no,
                     "peer_system": _peer_of(r.if_no), "account_id": r.account_id, "if_key": r.if_key, "http_status": h,
                     "detail": r.pms_detail or r.peer_detail, "client_ip": r.client_ip, "at": r.started_at},
                    # 기록 본문이 요약이면(대외비 이상) 자유글을 비운다. 그 밖은 운영 기록(사내·자사)
                    grade=ai.GRADE_SECRET if r.body_is_summary else ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN,
                    at=r.started_at)
    sec.set("by_result", by_result)
    sec.set("total", sum(by_result.values()))
    sec.set("biz_total", biz)
    return sec


def _run_result(r: SyJobRun) -> str:
    vals = {code_name(v) for v in (r.peer_result_cd, r.pms_result_cd) if v}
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
                 "result": res, "message": r.pms_detail or r.peer_detail},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.started_at)
    sec.set("failed", failed)
    sec.set("warned", warned)
    return sec


def _locked_at(s: Session, user: SyUser) -> datetime | None:
    """잠긴 시각: 그 사용자의 마지막 `계정상태변경` 감사 기록 중 잠김으로 바뀐 것."""
    q = (select(SyAuditLog).where(SyAuditLog.target_table == "sy_user", SyAuditLog.target_seq == user.user_seq,
                                  SyAuditLog.event_cd == code("1014", "계정상태변경", session=s))
         .order_by(SyAuditLog.audit_seq.desc()).limit(20))
    for lg in s.scalars(q):
        if lg.after_val and "잠김" in lg.after_val:
            return lg.occurred_at
    return None


def _group_user_seqs(s: Session, group_cds: list[str]) -> set[int]:
    q = (select(SyRoleGroupMember.user_seq).join(SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq)
         .where(SyRoleGroup.group_cd.in_(group_cds)))
    return set(s.scalars(q))


def _logins(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(LOGIN_FIELDS, lists=("items", "fail_top", "locked"))
    sec.set("mfa_supported", True)
    ok, mfa_fail = code("1013", "성공", session=s), code("1013", "2단계인증실패", session=s)
    admins = _group_user_seqs(s, [ADMIN_GROUP])

    mfa_users = _group_user_seqs(s, config_list("01.login.mfa_groups", ["SYSADMIN", "PARTNER"], session=s))
    fails: dict[str, list[datetime]] = {}
    n_fail = n_mfa_fail = n_admin = 0
    rows = s.scalars(select(SyLoginLog).where(SyLoginLog.attempted_at >= w.since, SyLoginLog.attempted_at <= w.until))
    for r in rows:
        uid = r.login_id  # 없는 사용자도 기록이 입력값을 남긴다
        if r.result_cd != ok:
            n_fail += 1
            fails.setdefault(uid or "(없음)", []).append(r.attempted_at)
        if r.result_cd == mfa_fail:
            n_mfa_fail += 1
            sec.add({"kind": "2단계인증실패", "user_id": uid, "at": r.attempted_at, "client_ip": r.client_ip,
                     "result": code_name(r.result_cd)}, grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.attempted_at)
        elif r.result_cd == ok and r.user_seq in admins:
            n_admin += 1
            sec.add({"kind": "관리자로그인", "user_id": uid, "at": r.attempted_at, "client_ip": r.client_ip,
                     "mfa": r.user_seq in mfa_users, "result": code_name(r.result_cd)},
                    grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=r.attempted_at)
    for uid, times in sorted(fails.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:5]:
        sec.add({"user_id": uid, "count": len(times), "last_at": max(times)}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="fail_top", at=max(times))
    locked = list(s.scalars(select(SyUser).where(SyUser.acct_status_cd == code("1006", "잠김", session=s),
                                                 SyUser.is_deleted == False)))  # noqa: E712
    for u in locked:
        la = _locked_at(s, u)
        sec.add({"user_id": u.login_id, "fail_count": u.fail_count, "locked_at": la}, grade=ai.GRADE_INTERNAL,
                origin=ai.ORIGIN_OWN, into="locked", at=la)
    sec.set("failed_logins", n_fail)
    sec.set("mfa_failed", n_mfa_fail)
    sec.set("admin_logins", n_admin)
    sec.set("locked_accounts", len(locked))
    return sec


def _projects_origin(s: Session, pjt_list: str | None) -> int | None:
    """엑셀 내보내기 기록의 출처: `pjt_list`(대외비 이상 프로젝트 번호 목록)의 프로젝트 출처. 여럿이면 더 엄격한(큰) 쪽, 없으면 `None`."""
    ids = [int(x) for x in (pjt_list or "").replace("[", "").replace("]", "").replace(" ", "").split(",") if x.isdigit()]
    if not ids:
        return None
    levels = [_origin_level(c) for c in s.scalars(select(PjProject.data_origin_cd).where(PjProject.pjt_seq.in_(ids)))]
    levels = [lv for lv in levels if lv is not None]
    return max(levels) if levels else None


def _access(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(ACCESS_FIELDS, grade4_keys=("grade4_denied", "grade4_downloaded"))
    users = {u.user_seq: u.login_id for u in s.scalars(select(SyUser))}
    denied_cd = code("1015", "거부", session=s)
    denied = 0
    q = select(SyDownloadLog).where(SyDownloadLog.downloaded_at >= w.since, SyDownloadLog.downloaded_at <= w.until,
                                    SyDownloadLog.result_cd == denied_cd)
    for r in s.scalars(q):
        denied += 1
        sec.add({"source": "엑셀내보내기", "ref_kind": "메뉴", "ref_no": r.menu_cd, "user_id": users.get(r.user_seq),
                 "client_ip": r.client_ip, "reason": r.deny_reason, "result": code_name(r.result_cd), "at": r.downloaded_at},
                grade=grade_level(r.max_grade_cd, session=s) or None, origin=_projects_origin(s, r.pjt_list), at=r.downloaded_at,
                grade4_key="grade4_denied")
    sec.set("denied", denied)
    # 대외비 이상 파일 내려받기(성공만 기록): 통제기술만 센다. 목록에는 싣지 않는다(거부 항목이 아니다).
    downloaded = 0
    g4 = 0
    q = select(DvDownloadLog.sec_grade).where(DvDownloadLog.down_at >= w.since, DvDownloadLog.down_at <= w.until)
    for grade_cd in s.scalars(q):
        lv = grade_level(grade_cd, session=s)
        if lv >= ai.GRADE_SECRET:
            downloaded += 1
        if lv >= ai.GRADE_CONTROLLED:
            g4 += 1
    sec.set("secret_downloaded", downloaded)
    sec.counts["grade4_downloaded"] = g4
    return sec


def _mail(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(MAIL_FIELDS)
    st = {n: code("1104", n, session=s) for n in ("발송", "실패", "건너뜀", "메일없음")}
    base = select(func.count()).select_from(NtMail).where(NtMail.queued_at >= w.since, NtMail.queued_at <= w.until)
    sec.set("sent", int(s.scalar(base.where(NtMail.status_cd == st["발송"])) or 0))
    sec.set("failed", int(s.scalar(base.where(NtMail.status_cd == st["실패"])) or 0))
    sec.set("recorded_only", int(s.scalar(base.where(NtMail.status_cd.in_([st["건너뜀"], st["메일없음"]]))) or 0))
    q = select(NtMail).where(NtMail.queued_at >= w.since, NtMail.queued_at <= w.until, NtMail.status_cd == st["실패"])
    for m in s.scalars(q):
        rule_cd = s.scalars(select(NtRule.rule_cd).join(NtItem, NtItem.rule_seq == NtRule.rule_seq)
                            .where(NtItem.mail_seq == m.mail_seq)).first()
        sec.add({"mail_seq": m.mail_seq, "rule_cd": rule_cd, "to_addr": m.to_addr, "subject": m.subject,
                 "error": m.last_error, "at": m.queued_at}, grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=m.queued_at)
    return sec


def _keys(s: Session, w: ai.Window) -> ai.Section:
    sec = ai.Section(KEY_FIELDS)
    today = w.until.date()
    q = select(IfAccount).where(IfAccount.use_yn == True, IfAccount.valid_to.is_not(None),  # noqa: E712
                                IfAccount.valid_to >= today, IfAccount.valid_to <= today + timedelta(days=KEY_DAYS))
    for a in s.scalars(q):
        sec.add({"account_id": a.account_id, "peer_system": code_name(a.peer_system_cd),
                 "direction": code_name(a.direction_cd), "valid_to": a.valid_to, "days_left": (a.valid_to - today).days},
                grade=ai.GRADE_INTERNAL, origin=ai.ORIGIN_OWN, at=datetime.combine(a.valid_to, datetime.min.time()))
    sec.set("expiring", len(sec.lists["items"]))
    return sec


@if_endpoint("IF-AI-01", "/pms/ai/ops-summary", method="GET")
def ops_summary(req: InboundRequest) -> InboundResult:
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
    return InboundResult(processed=1, if_key=f"{ai.iso(w.since)}~{ai.iso(w.until)}", data=data)


# ================================================================ IF-AI-02 계정 상태

ACCOUNT_FIELDS = ai.kinds(
    ident=["emp_no", "user_id"],
    ops=["exists", "status", "status_raw", "locked_at", "fail_count", "last_login_at", "pw_changed_at", "pw_expires_at",
         "mfa_target", "groups", "external"])


def _user_of(s: Session, emp_no: str) -> SyUser | None:
    """사번으로 찾는다. 시스템 계정(`pmsadmin` 등)은 사번이 비어 있어 사용자 ID로도 찾는다(그래야 관리자를 거절할 수 있다)."""
    u = s.scalars(select(SyUser).where(SyUser.emp_no == emp_no, SyUser.is_deleted == False)).first()  # noqa: E712
    if u is None:
        u = s.scalars(select(SyUser).where(SyUser.login_id == emp_no, SyUser.emp_no.is_(None),
                                           SyUser.is_deleted == False)).first()  # noqa: E712
    return u


@if_endpoint("IF-AI-02", "/pms/ai/accounts/{emp_no}", method="GET")
def account_status(req: InboundRequest) -> InboundResult:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    req_emp_no = req.query.get("req_emp_no")
    ai.check_target(emp_no, req_emp_no)
    u = _user_of(s, emp_no)
    data: dict = {"emp_no": emp_no, "exists": u is not None}
    if u is None:
        data.update(user_id=None, status=ai.STATUS_NONE, status_raw=None)
    else:
        raw = code_name(u.acct_status_cd)
        days = config("01.login.pw_valid_days", 90, session=s)
        data.update(
            user_id=u.login_id, status=ai.common_status(raw, ai.STATUS_MAP_PMS), status_raw=raw,
            locked_at=_locked_at(s, u) if raw == "잠김" else None, fail_count=u.fail_count,
            last_login_at=u.last_login_at, pw_changed_at=u.pw_changed_at,
            pw_expires_at=(u.pw_changed_at + timedelta(days=int(days))) if (u.pw_changed_at and days) else None,
            mfa_target=mfa_required(s, u), groups=[g.group_name for g in groups_of(s, u.user_seq)],
            external=code_name(u.user_kind_cd) == "협력업체")
    # 기록의 연동 키에 요청자 사번을 남긴다(02 2.3절)
    return InboundResult(processed=1, if_key=f"{emp_no}:{req_emp_no}",
                         data=ai.record_response(SYSTEM, data, ACCOUNT_FIELDS))


# ================================================================ IF-AI-04 퇴직자 계정 상태

@if_endpoint("IF-AI-04", "/pms/ai/accounts/retired")
def retired_accounts(req: InboundRequest) -> InboundResult:
    """사번 목록(1~200)의 계정 상태. 이름·부서·그룹 등은 싣지 않는다. 퇴직 여부는 따지지 않는다(허브가 ERP 원본으로 정한다)."""
    emp_nos = ai.parse_emp_nos(req.payload)
    items = []
    for no in emp_nos:
        u = _user_of(req.session, no)
        items.append(ai.retired_item(no, exists=u is not None,
                                     raw_status=code_name(u.acct_status_cd) if u is not None else None,
                                     last_login_at=u.last_login_at if u is not None else None, mapping=ai.STATUS_MAP_PMS))
    return InboundResult(processed=len(items), if_key=f"{len(items)}명", data={"items": items})


# ================================================================ IF-AI-11 잠금 해제, IF-AI-12 비밀번호 재설정

def _approval_key(p) -> str | None:
    return str(p.get("approval_no"))[:100] if isinstance(p, dict) and p.get("approval_no") else None


def _is_admin(s: Session, u: SyUser) -> bool:
    return code_name(u.user_kind_cd) == "시스템" or u.user_seq in _group_user_seqs(s, [ADMIN_GROUP])


def _target(s: Session, emp_no: str, what: str) -> SyUser | None:
    u = _user_of(s, emp_no)
    if u is not None and _is_admin(s, u):
        raise Conflict("관리자 계정은 연동으로 %s할 수 없습니다(사람 절차로만)." % what, code="not_allowed")
    return u


def _status_audit(u: SyUser, before: str, a: ai.ActionRequest, account_id: str, what: str, *, s: Session) -> None:
    """감사 기록 `계정상태변경`: 행위자 칸에 `연동:계정(승인 번호)`, 사유에 승인자 사번."""
    with ctxmod.use(actor_label=a.actor(account_id)):
        audit("계정상태변경", "sy_user", u.user_seq, u.login_id, {"acct_status": before}, {"acct_status": "사용"},
              f"{what}: 승인자 {a.approver_emp_no}, {a.reason[:300]}", session=s)


@if_endpoint("IF-AI-11", "/pms/ai/accounts/{emp_no}/unlock", key_of=_approval_key)
def unlock(req: InboundRequest) -> InboundResult:
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    u = _target(s, emp_no, "잠금 해제")
    raw = code_name(u.acct_status_cd) if u is not None else None
    if u is None or raw != "잠김":
        raise Conflict(f"잠긴 계정이 아닙니다(상태 {ai.common_status(raw, ai.STATUS_MAP_PMS)}).", code="not_locked",
                       status_now=ai.common_status(raw, ai.STATUS_MAP_PMS))
    u.acct_status_cd = code("1006", "사용", session=s)
    u.fail_count = 0
    s.flush()
    _status_audit(u, raw, a, req.account_id, "연동 잠금 해제", s=s)
    return InboundResult(processed=1, if_key=a.approval_no, data={
        "result": "ok", "status_before": ai.common_status(raw, ai.STATUS_MAP_PMS), "status_after": ai.STATUS_ACTIVE,
        "status_before_raw": raw, "status_after_raw": "사용"})


@if_endpoint("IF-AI-12", "/pms/ai/accounts/{emp_no}/password-reset", key_of=_approval_key)
def password_reset(req: InboundRequest) -> InboundResult:
    """관리자 화면 `비밀번호 초기화`와 같은 처리(`send_temp_password`, 규칙 `SY-PW-RESET`)로 본인 메일에 임시 비밀번호를 보낸다.
    잠겼으면 함께 푼다. 비밀번호는 응답·연동 기록·감사 기록 어디에도 없다(메일 본문에만)."""
    s = req.session
    emp_no = req.path_params.get("emp_no", "")
    a = ai.parse_action(req.payload, emp_no)
    u = _target(s, emp_no, "비밀번호를 재설정")
    raw = code_name(u.acct_status_cd) if u is not None else None
    status = ai.common_status(raw, ai.STATUS_MAP_PMS)
    if status not in (ai.STATUS_ACTIVE, ai.STATUS_LOCKED):
        raise Conflict(f"비밀번호를 재설정할 수 없는 상태입니다({status}).", code="not_allowed", status_now=status)
    to = (u.email or "").strip()
    if not to:
        raise Invalid("임시 비밀번호를 보낼 메일 주소가 없습니다.", code="메일없음")
    if raw != "사용":  # 알림이 만들어지려면 계정이 `사용`이어야 한다
        u.acct_status_cd = code("1006", "사용", session=s)
        s.flush()
        _status_audit(u, raw, a, req.account_id, "연동 비밀번호 재설정(잠금 해제)", s=s)
    u.fail_count = 0
    if not send_temp_password(s, u, "SY-PW-RESET"):
        raise Conflict("임시 비밀번호 메일을 보내지 못했습니다. 아무것도 바뀌지 않았습니다.", code="mail_failed")
    end_sessions(u.user_seq, "관리자", session=s)
    with ctxmod.use(actor_label=a.actor(req.account_id)):
        audit("비밀번호초기화", "sy_user", u.user_seq, u.login_id, None, {"pw_type": "임시", "method": "임시비밀번호"},
              f"연동 재설정: 승인자 {a.approver_emp_no}, {a.reason[:300]}", session=s)  # 비밀번호 값은 넣지 않는다
    return InboundResult(processed=1, if_key=a.approval_no, data={
        "result": "ok", "method": "임시비밀번호", "mailed_to": ai.mask_email(to),
        "status_before": status, "status_after": ai.STATUS_ACTIVE})


