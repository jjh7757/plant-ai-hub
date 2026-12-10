"""데이터북(db) 테이블 — MES 06 6.4~6.6절. 11개. 폴더 이름만 `book`이고 테이블 이름은 설계서대로 `db_…`다.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(01 모델과 같다).
- 설계서 표에 "NULL"이 적히지 않은 칸은 NOT NULL이다. 숫자 칸은 기본값 0, 비트 칸은 기본값 0이다.
- 6.0절 "@audited" 대상(`db_tmpl`, `db_tmpl_sec`, `db_book`)은 `__change_log__ = True`. 나머지는 자기 이력(`db_book_hist`)이 있다.
- 발행 이력(`db_issue`, `db_issue_file`)·제출 기록(`db_submit`)은 지우지 않는다. `@purge`를 걸지 않는다.
- `db_book`의 고유 (`plant_seq`, `unit_no`)는 "상태가 `무효`가 아닌 것"만이라 DB 제약으로 걸지 못한다
  (코드값을 모델이 모른다). 일반 색인만 두고 데이터북 만들기 처리가 지킨다.
"""

from __future__ import annotations

from sqlalchemy import Index, LargeBinary, UniqueConstraint
from sqlalchemy.dialects import mssql

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, NText, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.4 데이터북 템플릿


class DbTmpl(Base, AuditMixin):
    """데이터북 템플릿."""

    __tablename__ = "db_tmpl"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("tmpl_cd", "rev_no", name="ux_db_tmpl_cd_rev"),)
    tmpl_seq = pk(Int, auto=True)
    tmpl_cd = req(Str(20))
    rev_no = req(Int, default=0)
    tmpl_name = req(NStr(100))
    rev_status = req(Code)  # 1510
    apply_pjt_prefix = opt(NStr(200))
    effective_date = req(D)
    approved_by = opt(Int)
    approved_at = opt(DT)
    rev_reason = opt(NStr(500))
    remark = opt(NStr(200))


class DbTmplSec(Base, AuditMixin):
    """템플릿 목차 항목."""

    __tablename__ = "db_tmpl_sec"
    __change_log__ = True
    tmpl_seq = pk(Int)
    sec_no = pk(Str(4))
    sec_name = req(NStr(100))
    req_kind = req(Code)  # 6511
    src_kind = req(Code)  # 6513
    src_filter = opt(NStr(100))
    na_rule = req(Str(12), default="없음")
    guide_text = opt(NStr(200))
    print_order = req(Int, default=0)


# ---------------------------------------------------------------- 6.5 데이터북·목차·수록


class DbBook(Base, AuditMixin):
    """데이터북."""

    __tablename__ = "db_book"
    __change_log__ = True
    __table_args__ = (Index("ix_db_book_plant_unit", "plant_seq", "unit_no"),)
    book_seq = pk(Int, auto=True)
    book_no = req(Str(40), unique=True)  # DB- + 호기번호
    plant_seq = req(Int)
    pjt_no = req(Str(20))
    unit_no = req(Str(30))
    pjt_name = req(NStr(200))
    cust_name = req(NStr(100))
    unit_name = req(NStr(200))
    tmpl_seq = req(Int)  # db_tmpl
    status = req(Code)  # 6510
    cur_rev = opt(Int)
    deliv_plan_date = opt(D)
    deliv_date_src = req(Str(4), default="없음")  # 연동·없음
    base_date = req(D)
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512
    created_kind = req(Str(4))  # 자동·수동
    last_check_seq = opt(Int)  # db_check_run
    block_cnt = req(Int, default=0)
    warn_cnt = req(Int, default=0)
    changed_after_issue = flag()
    change_note = opt(NStr(500))
    void_reason = opt(NStr(200))
    remark = opt(NStr(200))


class DbBookSec(Base, AuditMixin):
    """데이터북 목차. 만들 때 템플릿의 목차 항목을 복사한다."""

    __tablename__ = "db_book_sec"
    book_seq = pk(Int)
    sec_no = pk(Str(4))
    sec_name = req(NStr(100))
    req_kind = req(Code)  # 6511
    src_kind = req(Code)  # 6513
    src_filter = opt(NStr(100))
    na_rule = req(Str(12), default="없음")
    guide_text = opt(NStr(200))
    fill_status = req(Code)  # 6512
    item_cnt = req(Int, default=0)
    na_auto = flag()
    na_reason = opt(NStr(200))
    na_by = opt(Int)
    na_at = opt(DT)
    last_collect_at = opt(DT)


class DbBookItem(Base, AuditMixin):
    """수록 항목."""

    __tablename__ = "db_book_item"
    __table_args__ = (UniqueConstraint("book_seq", "collect_key", name="ux_db_book_item_collect"),)
    bitem_seq = pk(Int, auto=True)
    book_seq = req(Int)  # db_book
    sec_no = req(Str(4))
    line_no = req(Int)
    title = req(NStr(200))
    src_kind = req(Code)  # 6513
    src_table = opt(Str(30))
    src_seq = opt(BigId)
    src_no = opt(Str(40))
    collect_key = req(Str(100))
    plan_seq = opt(Int)  # wo_plan
    item_seq = opt(Int)  # md_item
    attach_group_seq = req(Int)  # sy_attach_group
    file_cnt = req(Int, default=0)
    sec_grade = req(Code)  # 1511
    item_status = req(Code)  # 6521
    add_kind = req(Str(4))  # 자동·사람
    added_by = req(Int)
    added_at = req(DT)
    last_seen_at = opt(DT)
    excluded_by = opt(Int)
    excluded_at = opt(DT)
    exclude_reason = opt(NStr(200))


# ---------------------------------------------------------------- 6.6 점검·발행·제출


class DbCheckRun(Base, AuditMixin):
    """점검 실행."""

    __tablename__ = "db_check_run"
    check_seq = pk(Int, auto=True)
    book_seq = req(Int)  # db_book
    run_kind = req(Code)  # 6516
    run_at = req(DT)
    run_by = req(Int)
    target_rev = opt(Int)
    block_cnt = req(Int, default=0)
    warn_cnt = req(Int, default=0)
    pass_cnt = req(Int, default=0)
    result = req(Code)  # 6515
    job_run_seq = opt(BigId)  # sy_job_run


class DbCheckItem(Base, AuditMixin):
    """점검 결과."""

    __tablename__ = "db_check_item"
    check_seq = pk(Int)
    line_no = pk(Int)
    check_cd = req(Code)  # 6514
    result = req(Code)  # 6515
    target_text = opt(NStr(1000))
    target_cnt = req(Int, default=0)
    detail = opt(NStr(1000))
    src_call = req(Str(60))
    link_program = opt(Str(10))


class DbIssue(Base, AuditMixin):
    """발행 이력."""

    __tablename__ = "db_issue"
    __table_args__ = (UniqueConstraint("book_seq", "rev_no", name="ux_db_issue_book_rev"),)
    issue_seq = pk(Int, auto=True)
    book_seq = req(Int)  # db_book
    rev_no = req(Int, default=0)
    issue_kind = req(Code)  # 6517
    issued_at = req(DT)
    issued_by = req(Int)
    check_seq = req(Int)  # db_check_run
    base_date = req(D)
    pjt_name = req(NStr(200))
    cust_name = req(NStr(100))
    unit_name = req(NStr(200))
    file_cnt = req(Int, default=0)
    retain_until = req(D)
    toc_attach_group_seq = req(Int)
    rev_reason = opt(NStr(500))
    sec_grade = req(Code)  # 1511
    toc_snapshot = opt(NText)  # JSON: 발행 때의 목차 줄(요구·수록 상태·수록 수·해당없음 사유). 발행 Rev 목차 출력이 이 값으로 그린다(5.10절 규칙 ①, 12절)


class DbIssueFile(Base, AuditMixin):
    """발행 수록 파일. 발행 때의 수록 목록을 파일 단위로 고정한다."""

    __tablename__ = "db_issue_file"
    issue_seq = pk(Int)
    line_no = pk(Int)
    sec_no = req(Str(4))
    bitem_seq = req(Int)  # db_book_item
    title = req(NStr(200))
    src_no = opt(Str(40))
    attach_group_seq = req(Int)  # sy_attach_file
    serl = req(Int)
    file_name = req(NStr(200))
    file_hash = req(Char(64))
    page_count = opt(Int)
    sec_grade = req(Code)  # 1511


class DbSubmit(Base, AuditMixin):
    """제출 기록."""

    __tablename__ = "db_submit"
    submit_seq = pk(Int, auto=True)
    book_seq = req(Int)  # db_book
    issue_seq = req(Int)  # db_issue
    submit_date = req(D)
    to_kind = req(Code)  # 6518
    to_org = req(NStr(100))
    to_name = opt(NStr(50))
    method = req(Code)  # 6519
    receipt_attach_group_seq = opt(Int)
    export_cnt = req(Int, default=0)
    export_at = opt(DT)
    export_by = opt(Int)
    # 내려받기 표(12절): [반출](POST)이 반출 묶음 zip을 만들어 두고 한 번만 쓰는 짧은 표를 남긴다. GET export.zip은 표로 이 zip을 내주고 표를 지운다
    export_ticket = opt(Str(64))
    export_ticket_user = opt(Int)  # 표를 받은 사용자(user_seq)
    export_ticket_until = opt(DT)
    export_zip = opt(LargeBinary().with_variant(mssql.VARBINARY("max"), "mssql"))
    export_zip_name = opt(NStr(200))
    remark = opt(NStr(200))


class DbBookHist(Base, AuditMixin):
    """데이터북 이력."""

    __tablename__ = "db_book_hist"
    hist_seq = pk(BigId, auto=True)
    book_seq = req(Int)  # db_book
    event = req(Code)  # 6520
    rev_no = opt(Int)
    sec_no = opt(Str(4))
    detail = req(NStr(500))
    by_user = opt(Int)
    at = req(DT)
