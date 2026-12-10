"""ERP 연동(ex) 테이블 — 그룹웨어 04 6.2~6.4절. 8개.

- 공통 칸은 `AuditMixin`. 기록 테이블(`ex_open_log`, `ex_draft_reject`)은 `created_*`만 있다(04 6.0절).
- 외래 키는 걸지 않는다(04 6.0절 "다른 문서의 테이블에 쓰지 않는다", 개요 5.2절). 같은 문서 안의 부모-자식도 01과 같이
  정수 칸으로만 잇는다.
- 금액은 `decimal(19,5)`(`Qty`). ERP에서 온 값은 ERP 형식 그대로: 문서 종류 코드 varchar(30), ERP 문서 번호 varchar(30),
  회차 smallint(04 6.0절).
- 비밀을 담지 않는다: 토큰은 SHA-256 해시(`token_hash`)만(04 6.0절).
- `@audited` 대상(04 6.2절): `ex_doc_map`, `ex_map_field`.
- 코드값: 4501~4511은 04 3.1절, 2504는 02, 1508·1509는 01.
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint, text

from plant_common.db import AuditMixin, CreatedByMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, Qty, SmallInt, Str

from ...db import Base
from ..cols import DT3, flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 매핑


class ExDocMap(Base, AuditMixin):
    """연동 문서 매핑. 행은 지우지 않는다. 한 문서 종류에 연동 양식 하나, 한 양식은 한 문서 종류에만."""

    __tablename__ = "ex_doc_map"
    __change_log__ = True
    map_seq = pk(Int, auto=True)
    doc_kind_cd = req(Str(30), unique=True)  # ApprovalReqPMS 등. 저장 뒤 바꿀 수 없다
    doc_kind_name = req(NStr(50))
    form_seq = req(Int, unique=True)  # 02 fm_form. 양식종류 연동만
    title_tpl = req(NStr(100))
    amount_key = req(Str(30))  # 머리표 필드 키(역할 결재금액)
    send_coop_yn = flag()
    comment_mode = req(Code)  # 4510
    pm_required = req(Str(4))  # 필수 · 조건 · 없음
    erp_confirm_name = opt(NStr(50))
    erp_expect_use_yn = flag()
    erp_seen_form_cd = opt(Str(30))
    erp_seen_kind_name = opt(NStr(50))
    erp_seen_confirm_name = opt(NStr(50))
    erp_seen_at = opt(DT)
    use_yn = flag()
    phase = req(SmallInt)  # tinyint 1·2
    sort_order = req(Int)


class ExMapField(Base, AuditMixin):
    """필드 정의. 명세표의 합계 행 여부와 행 수 최대는 `field_no` = 0 머리 행에 둔다(`sum_yn`, `width`)."""

    __tablename__ = "ex_map_field"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("map_seq", "part_kind", "field_key"),)
    map_seq = pk(Int)
    part_kind = pk(Code)  # 4503
    field_no = pk(SmallInt)  # tinyint
    field_key = req(Str(30))
    label = req(NStr(30))
    field_type = req(Code)  # 2504
    required_yn = flag()
    sum_yn = flag()
    role_cd = req(Code)  # 4504
    width = opt(SmallInt)  # tinyint
    show_doc_yn = flag()
    show_list_yn = flag()
    ever_received_yn = flag()  # 1이면 지울 수 없다


# ---------------------------------------------------------------- 6.3 작성 건


class ExDraft(Base, AuditMixin):
    """연동 작성 건. 같은 (문서 종류, ERP 문서 번호, 회차)에 작성중·상신됨은 하나."""

    __tablename__ = "ex_draft"
    # 4501 작성중 = 4501001, 상신됨 = 4501002(끝 3자리 순). 필터 유일 색인.
    __table_args__ = (
        Index("uq_ex_draft_active_round", "doc_kind_cd", "erp_doc_no", "appr_round", unique=True,
              mssql_where=text("status IN ('4501001', '4501002')"),
              sqlite_where=text("status IN ('4501001', '4501002')")),
        Index("ix_ex_draft_status_expires", "status", "expires_at"),
        Index("ix_ex_draft_drafter_status", "drafter_emp_no", "status"),
        Index("ix_ex_draft_kind_no_round", "doc_kind_cd", "erp_doc_no", "appr_round"),
    )
    draft_seq = pk(Int, auto=True)
    draft_no = req(Str(20), unique=True)  # EX20261118-0001
    map_seq = req(Int)
    doc_kind_cd = req(Str(30))
    erp_doc_no = req(Str(30))
    appr_round = req(SmallInt)  # smallint
    if_request_id = req(Char(36), unique=True)
    status = req(Code)  # 4501
    drafter_emp_no = req(Str(20))
    drafter_user_seq = req(Int)
    draft_dept_cd = req(Str(10))
    erp_user_id = opt(Str(50))
    form_seq = req(Int)
    title = req(NStr(200))
    body_json = opt(NText)  # 만료·취소 뒤 7일이 지나면 NULL
    body_hash = req(Char(64))
    erp_body_hash = req(Char(64))
    amount = opt(Qty)
    pjt_no = opt(Str(20))
    pjt_pm_emp_no = opt(Str(20))
    erp_sec_grade = req(Code)  # 1508
    sec_grade = req(Code)  # 1508
    data_origin = req(Code)  # 1509
    attach_group_seq = opt(Int)  # sy_attach_group. owner_doc 04
    attach_count = req(SmallInt, default=0)  # tinyint
    suggested_json = opt(NText)
    suggest_block_cnt = req(SmallInt, default=0)  # tinyint
    suggest_warn_cnt = req(SmallInt, default=0)  # tinyint
    received_at = req(DT)
    expires_at = req(DT)
    token_hash = opt(Char(64))
    token_issued_at = opt(DT)
    token_issue_cnt = req(SmallInt, default=1)  # tinyint
    token_used_at = opt(DT)
    token_void_reason = opt(Str(10))  # 사용·재발급·폐기·만료·취소
    open_deny_cnt = req(SmallInt, default=0)  # tinyint
    doc_seq = opt(Int)  # 03 ap_doc
    submitted_at = opt(DT)
    closed_at = opt(DT)
    close_reason = opt(NStr(200))
    purged_at = opt(DT)


class ExOpenLog(Base, CreatedByMixin):
    """작성 화면 주소 열기 기록. 넣기·읽기만. 01 `@purge`(2년). 토큰과 토큰 해시는 남기지 않는다."""

    __tablename__ = "ex_open_log"
    open_seq = pk(BigId, auto=True)
    opened_at = req(DT3)  # datetime2(3)
    req_draft_no = req(Str(30))  # 요청한 값 그대로
    draft_seq = opt(Int)
    result = req(Code)  # 4502
    user_seq = opt(Int)
    emp_no = opt(Str(20))
    client_ip = req(Str(45))
    session_hash = opt(Char(12))
    ua_family = opt(Str(30))


class ExDraftReject(Base, CreatedByMixin):
    """IF-GW-02 받기 거절. 넣기·읽기만. 01 `@purge`(1년). 매핑이 없는 문서 종류도 남는다."""

    __tablename__ = "ex_draft_reject"
    rej_seq = pk(BigId, auto=True)
    received_at = req(DT)
    if_request_id = req(Char(36))  # 01 if_log와 잇는다
    doc_kind_cd = req(Str(30))
    erp_doc_no = opt(Str(30))
    appr_round = opt(SmallInt)  # smallint
    drafter_emp_no = opt(Str(20))
    erp_form_cd = opt(Str(30))
    http_status = req(SmallInt)  # smallint. 422·409
    reason_cd = req(Code)  # 4509
    message = req(NStr(500))


# ---------------------------------------------------------------- 6.4 연동 문서와 이벤트·회신


class ExLink(Base, AuditMixin):
    """연동 문서. 상신 한 번(= 결재 문서 하나)이 한 행. ERP `sy_appr_link`의 맞은편. 지우지 않는다."""

    __tablename__ = "ex_link"
    __table_args__ = (
        UniqueConstraint("doc_kind_cd", "erp_doc_no", "appr_round"),
        Index("ix_ex_link_state_reply", "link_state", "last_reply_kind"),
        Index("ix_ex_link_notify_state", "notify_state"),
        Index("ix_ex_link_kind_no", "doc_kind_cd", "erp_doc_no"),
    )
    link_seq = pk(Int, auto=True)
    doc_seq = req(Int, unique=True)  # 03 ap_doc
    doc_id = req(Str(20), unique=True)
    draft_seq = req(Int)
    map_seq = req(Int)
    doc_kind_cd = req(Str(30))
    erp_doc_no = req(Str(30))
    appr_round = req(SmallInt)  # smallint
    form_name_snap = req(NStr(50))
    drafter_emp_no = req(Str(20))
    sec_grade = req(Code)  # 1508
    link_state = req(Code)  # 4508
    doc_no = opt(Str(30))
    submitted_at = req(DT)
    ended_at = opt(DT)  # 표는 NULL 여부를 적지 않았다. 상신 때 만드는 행이라 끝난 일시가 아직 없어 NULL 허용(보고)
    last_event_serl = req(Int, default=0)
    last_ack_serl = req(Int, default=0)
    notify_state = req(Code)  # 4507
    notify_wait_since = opt(DT)
    last_notified_at = opt(DT)
    done_acked_yn = flag()
    reply_cnt = req(SmallInt, default=0)  # tinyint
    last_reply_serl = opt(Int)
    last_reply_kind = opt(Code)  # 4506
    last_reply_at = opt(DT)
    slip_no = opt(Str(30))
    acct_slip_no = opt(Str(30))
    confirmed_at = opt(D)
    confirmer_name = opt(NStr(50))
    canceled_at = opt(DT)
    canceled_by_name = opt(NStr(50))
    reject_reason = opt(NStr(500))


class ExEvent(Base, AuditMixin):
    """보낸 이벤트. `send_state`는 01 `if_outbox.state`의 읽기 쉬운 사본."""

    __tablename__ = "ex_event"
    link_seq = pk(Int)
    event_serl = pk(Int)  # 01이 매긴 seq_no(문서마다 1부터)
    event_kind = req(Code)  # 4505
    actor_emp_no = req(Str(20))
    actor_name = req(NStr(50))
    line_no = opt(SmallInt)  # tinyint. 기안 칸 0
    line_kind = opt(Code)  # 2506
    acting_yn = flag()
    orig_emp_no = opt(Str(20))
    comment_sent_yn = flag()
    event_at = req(DT)
    outbox_seq = req(BigId)  # 01 if_outbox
    send_state = req(Code)  # 4507
    http_status = opt(SmallInt)  # smallint
    acked_at = opt(DT)
    erp_skipped_yn = flag()
    last_error = opt(NStr(500))


class ExReply(Base, AuditMixin):
    """받은 회신. 같은 순번이 두 번 오면 두 번째는 `recv_no` 2로 남고 반영하지 않는다."""

    __tablename__ = "ex_reply"
    link_seq = pk(Int)
    reply_serl = pk(Int)  # ERP가 문서마다 1부터 매김
    recv_no = pk(SmallInt)  # tinyint
    received_at = req(DT)
    if_request_id = req(Char(36))
    reply_kind = req(Code)  # 4506
    applied_yn = flag()
    reason = opt(NStr(500))
    erp_status = opt(NStr(20))  # 결재완료·결재중·상신전
    confirm_name = opt(NStr(50))
    confirmed_at = opt(D)
    confirmer_emp_no = opt(Str(20))
    confirmer_name = opt(NStr(50))
    slip_no = opt(Str(30))
    acct_slip_no = opt(Str(30))
    erp_user_name = opt(NStr(50))
    canceled_at = opt(DT)
    canceled_by_name = opt(NStr(50))
    result_json = opt(NStr(4000))
