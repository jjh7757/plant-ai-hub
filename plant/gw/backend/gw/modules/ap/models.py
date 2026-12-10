"""결재 문서와 결재함(ap) 테이블 — 그룹웨어 03 6.2~6.5절. 12개.

- 공통 칸은 `AuditMixin`. 기록 테이블(`ap_action_log`, `ap_view_log`, `ap_print_log`)은 `created_*`만 있다(03 6.0절).
  쌓기만 하는 기록이므로 공용 `CreatedByMixin`(created_by, created_at)을 쓴다.
- 외래 키는 걸지 않는다(03 6.0절 "외래 키 대신 01의 처리로 확인한다"). 02·04의 테이블은 정수·문자 칸으로만 가리킨다.
- 금액 `decimal(19,5)`는 공용 `Qty`(Numeric(19,5)).
- `@audited`는 `ap_folder`만이다(03 9.2절 표의 `@audited('ap_folder')`). 결재 문서 테이블은 처리 이력이 따로 남으므로 붙이지 않는다(6.0절).
- 코드값: 3501~3514는 03 3.1절, 2506·2516은 02, 1508·1509는 01.
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint, text

from plant_common.db import AuditMixin, CreatedByMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, Qty, SmallInt, Str

from ...db import Base
from ..cols import DT3, flag, opt, pk, req


def _not_null_unique(table: str, col: str) -> Index:
    """NULL이 아닌 값에만 거는 유일 색인(SQL Server의 유일 제약은 NULL 하나만 허용해서). SQLite도 같은 문법."""
    cond = text(f"{col} IS NOT NULL")
    return Index(f"uq_{table}_{col}", col, unique=True, mssql_where=cond, sqlite_where=cond)


# ---------------------------------------------------------------- 6.2 결재 문서


class ApDoc(Base, AuditMixin):
    """결재 문서. 상신 뒤에는 03의 처리 함수만 고친다."""

    __tablename__ = "ap_doc"
    __table_args__ = (
        _not_null_unique("ap_doc", "doc_id"),
        _not_null_unique("ap_doc", "doc_no"),
        _not_null_unique("ap_doc", "draft_seq"),
        Index("ix_ap_doc_status_drafter_submitted", "status", "drafter_emp_no", "submitted_at"),
        Index("ix_ap_doc_status_current_line", "status", "current_line_no"),
        Index("ix_ap_doc_form_status", "form_seq", "status"),
        Index("ix_ap_doc_pjt_no", "pjt_no"),
    )
    doc_seq = pk(Int, auto=True)
    doc_id = opt(Str(20))  # GW20261118-000007. 상신 때
    doc_no = opt(Str(30))  # PPR-2026-0031. 완료 때
    status = req(Code)  # 3501
    badge = opt(Code)  # 3502. 진행일 때만
    origin_kind = req(Code)  # 3511 일반·연동
    draft_seq = opt(Int)  # 04 ex_draft. 연동 문서만
    form_seq = req(Int)  # 02 fm_form
    form_name = req(NStr(50))  # 만들 때 양식 이름 사본
    doc_type = req(Code)  # 2502
    tpl_seq = req(Int)  # 02 fm_body_tpl(판)
    tpl_rev = req(Int)
    title = req(NStr(200))
    drafter_emp_no = req(Str(20))
    drafter_user_seq = req(Int)  # sy_user
    draft_dept_cd = req(Str(10))
    drafter_label = req(NStr(100))  # 상신 때 `이름 직급 (부서)` 사본
    sec_grade = req(Code)  # 1508
    data_origin = req(Code)  # 1509
    pjt_no = opt(Str(20))
    pjt_pm_emp_no = opt(Str(20))
    amount = opt(Qty)  # 금액 없는 양식은 NULL
    rule_seq = opt(Int)  # 상신 때 쓴 결재선 규칙
    reg_rev = opt(Int)  # 전결 규정 판
    reg_row_no = opt(Int)
    line_diff_cnt = req(SmallInt, default=0)  # tinyint
    line_diff_json = opt(NStr(2000))
    attach_group_seq = opt(Int)  # sy_attach_group
    submit_comment = opt(NStr(1000))
    current_line_no = opt(SmallInt)  # tinyint. 진행 아니면 NULL
    hold_since = opt(DT)
    saved_at = req(DT)
    submitted_at = opt(DT)
    ended_at = opt(DT)
    final_approver_emp_no = opt(Str(20))
    final_actor_emp_no = opt(Str(20))
    retain_until = opt(D)
    copy_from_doc_seq = opt(Int)
    # 설계서는 `rowversion`(SQL Server 전용)이다. 방언 전용 타입을 쓰지 않으므로 정수 일련으로 둔다. 처리가 올린다(보고).
    row_ver = req(Int, default=1)


class ApDocBody(Base, AuditMixin):
    """본문. `ap_doc`과 1:1."""

    __tablename__ = "ap_doc_body"
    doc_seq = pk(Int)
    body_json = req(NText)
    body_hash = req(Char(64))
    erp_body_hash = opt(Char(64))


# ---------------------------------------------------------------- 6.3 결재선


class ApLine(Base, AuditMixin):
    """결재선 칸. 순번 0은 기안 칸."""

    __tablename__ = "ap_line"
    __table_args__ = (
        Index("ix_ap_line_emp_status", "emp_no", "status"),
        Index("ix_ap_line_actor_acted", "actor_emp_no", "acted_at"),
    )
    doc_seq = pk(Int)
    line_no = pk(SmallInt)  # tinyint
    line_kind = req(Code)  # 2506 기안·결재·협조
    emp_no = req(Str(20))
    name_snap = req(NStr(50))
    dept_cd_snap = req(Str(10))
    dept_name_snap = req(NStr(50))
    grade_name_snap = req(NStr(20))
    duty_name_snap = req(NStr(20))
    status = req(Code)  # 3503
    rule_step_no = opt(SmallInt)  # tinyint
    fixed_yn = flag()
    final_auth_yn = flag()
    added_yn = flag()
    arrived_at = opt(DT)
    acted_at = opt(DT)
    action = opt(Code)  # 3504
    actor_emp_no = opt(Str(20))
    acting_yn = flag()
    absence_seq = opt(Int)  # 02 al_absence
    actor_name_snap = opt(NStr(50))  # 설계서 표는 NULL 여부를 적지 않았다. 처리 전에는 비어 있으므로 NULL 허용
    actor_dept_name_snap = opt(NStr(50))
    actor_grade_name_snap = opt(NStr(20))
    actor_duty_name_snap = opt(NStr(20))
    comment = opt(NStr(1000))
    coop_opinion = opt(Code)  # 3512. 협조 칸만
    replaced_from_emp_no = opt(Str(20))
    blocked_reason = opt(NStr(50))


class ApRecv(Base, AuditMixin):
    """수신·열람 줄."""

    __tablename__ = "ap_recv"
    recv_seq = pk(Int, auto=True)
    doc_seq = req(Int)
    recv_kind = req(Code)  # 2506 수신·열람
    target_kind = req(Code)  # 2516
    emp_no = opt(Str(20))
    dept_cd = opt(Str(10))  # 수신만
    label_snap = req(NStr(100))
    sort_no = req(SmallInt)  # tinyint


class ApRecvMember(Base, AuditMixin):
    """수신자 명단. 완료 때 수신 줄을 사람으로 펼친 것."""

    __tablename__ = "ap_recv_member"
    doc_seq = pk(Int)
    emp_no = pk(Str(20))
    recv_seq = req(Int)
    delivered_at = req(DT)
    status = req(Code)  # 3510
    confirmed_at = opt(DT)


# ---------------------------------------------------------------- 6.4 댓글·관계·개인문서함


class ApComment(Base, AuditMixin):
    """결재 댓글."""

    __tablename__ = "ap_comment"
    cmt_seq = pk(Int, auto=True)
    doc_seq = req(Int)
    writer_emp_no = req(Str(20))
    writer_label = req(NStr(100))
    body = req(NStr(1000))
    attach_group_seq = opt(Int)
    written_at = req(DT)
    deleted_yn = flag()
    deleted_at = opt(DT)


class ApDocRel(Base, AuditMixin):
    """문서 관계(참조문서·복사원본)."""

    __tablename__ = "ap_doc_rel"
    __table_args__ = (UniqueConstraint("from_doc_seq", "to_doc_seq", "rel_kind"),)
    rel_seq = pk(Int, auto=True)
    from_doc_seq = req(Int)  # 참조한 문서 / 사본
    to_doc_seq = req(Int)  # 참조된 문서 / 원본
    rel_kind = req(Code)  # 3509


class ApFolder(Base, AuditMixin):
    """개인문서함 묶음."""

    __tablename__ = "ap_folder"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("owner_user_seq", "folder_name"),)
    folder_seq = pk(Int, auto=True)
    owner_user_seq = req(Int)  # sy_user
    folder_name = req(NStr(50))
    show_progress_yn = flag()
    show_done_yn = flag()
    auto_form_seqs = opt(Str(200))  # form_seq 쉼표 목록
    sort_order = req(SmallInt)  # tinyint


class ApFolderDoc(Base, AuditMixin):
    """묶음에 담은 문서."""

    __tablename__ = "ap_folder_doc"
    folder_seq = pk(Int)
    doc_seq = pk(Int)
    added_kind = req(Code)  # 3514
    added_at = req(DT)


# ---------------------------------------------------------------- 6.5 기록(넣기·읽기만)


class ApActionLog(Base, CreatedByMixin):
    """처리 이력. 정리하지 않는다."""

    __tablename__ = "ap_action_log"
    act_seq = pk(BigId, auto=True)
    acted_at = req(DT3)  # datetime2(3)
    doc_seq = req(Int)
    doc_id = req(Str(20))
    form_seq = req(Int)
    form_name = req(NStr(50))
    sec_grade = req(Code)  # 1508. 처리 때의 문서 등급
    title_snap = req(NStr(200))
    action = req(Code)  # 3504
    line_no = opt(SmallInt)  # tinyint
    line_kind = opt(Code)  # 2506
    actor_emp_no = req(Str(20))  # 시스템이 한 것은 SYSTEM
    actor_label = req(NStr(100))
    acting_yn = flag()
    orig_emp_no = opt(Str(20))
    absence_seq = opt(Int)
    comment = opt(NStr(1000))
    reg_rev = opt(Int)
    reg_row_no = opt(Int)
    status_after = req(Code)  # 3501
    detail_json = opt(NStr(2000))
    client_ip = req(Str(45))
    session_hash = req(Char(12))


class ApViewLog(Base, CreatedByMixin):
    """열람 이력. 01 `@purge`로 10년 뒤 지운다."""

    __tablename__ = "ap_view_log"
    view_seq = pk(BigId, auto=True)
    viewed_at = req(DT3)  # datetime2(3)
    doc_seq = opt(Int)  # 없는 문서면 NULL
    req_key = req(Str(30))  # 요청에 든 값 그대로
    viewer_emp_no = req(Str(20))
    viewer_user_seq = req(Int)
    relation = req(NStr(20))
    path = req(Code)  # 3506
    result = req(Code)  # 3507
    deny_reason = opt(Code)  # 3508
    client_ip = req(Str(45))


class ApPrintLog(Base, CreatedByMixin):
    """인쇄 기록. 01 `@purge`로 지운다."""

    __tablename__ = "ap_print_log"
    print_seq = pk(BigId, auto=True)
    printed_at = req(DT3)  # datetime2(3)
    doc_seq = req(Int)
    doc_id = req(Str(20))
    emp_no = req(Str(20))
    sec_grade = req(Code)  # 1508
    options = req(Str(50))
    watermark_yn = flag()
    seal_use_no = opt(Str(20))  # 02 fm_seal_use_log.use_no
    pages = opt(SmallInt)  # smallint
    pdf_hash = opt(Char(64))
    result = req(Code)  # 3513
    deny_reason = opt(NStr(100))
    client_ip = req(Str(45))
