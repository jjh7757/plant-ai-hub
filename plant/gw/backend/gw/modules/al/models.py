"""결재선 규칙·전결 규정·즐겨찾는 결재선·부재·점검(al) 테이블 — 그룹웨어 02 6.5~6.9절. 9개.

- 공통 칸은 `AuditMixin`(02 6.0절). 외래 키는 걸지 않는다(02 6.0절 "외래 키 대신 01의 처리로 확인한다").
- 금액 `decimal(19,5)`는 공용 `Qty`(Numeric(19,5))다(02 6.0절).
- `@audited` 대상(02 6.0절): `al_line_rule`, `al_line_rule_step`, `al_final_reg`, `al_final_reg_row`, `al_duty_rank`,
  `al_absence`. 개인 설정 `al_fav_line`·`al_fav_line_item`과 `al_check_item`은 붙이지 않는다.
- 코드값 소분류는 "끝 3자리 순"(02 3.1절)이라 필터 색인의 `열림`(2514001)·`확정`(2512002)은 그 순서에서 왔다.
"""

from __future__ import annotations

from sqlalchemy import Index, UniqueConstraint, text

from plant_common.db import AuditMixin
from plant_common.db.types import Code, D, DT, Int, NStr, Qty, SmallInt, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.5 결재선 규칙


class AlLineRule(Base, AuditMixin):
    """결재선 규칙."""

    __tablename__ = "al_line_rule"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("form_seq", "rule_cd"),)  # rule_cd는 양식 안에서 유일
    rule_seq = pk(Int, auto=True)
    rule_cd = req(Str(10))  # R1 등
    form_seq = req(Int)  # fm_form
    rule_name = req(NStr(50))
    priority = req(SmallInt)  # smallint. 작은 수가 먼저
    cond_amount_from = opt(Qty)
    cond_amount_to = opt(Qty)
    cond_dept_cd = opt(Str(10))
    cond_dept_sub = flag()
    cond_pjt = opt(SmallInt)  # tinyint. NULL 무관, 1 프로젝트 문서만, 0 아닌 것만
    use_yn = flag()
    check_yn = flag()
    check_reason = opt(NStr(200))
    remark = opt(NStr(200))


class AlLineRuleStep(Base, AuditMixin):
    """규칙 단계."""

    __tablename__ = "al_line_rule_step"
    __change_log__ = True
    rule_seq = pk(Int)
    step_no = pk(SmallInt)  # tinyint
    line_kind = req(Code)  # 2506 결재·협조·수신·열람
    who_kind = req(Code)  # 2507
    who_dept_cd = opt(Str(10))
    who_duty_cd = opt(Code)  # ERP 2005
    who_emp_no = opt(Str(20))
    up_level = opt(SmallInt)  # tinyint
    label = req(NStr(30))
    if_missing = req(Code)  # 2508
    fixed_yn = flag()
    remark = opt(NStr(200))


# ---------------------------------------------------------------- 6.6 전결 규정


class AlFinalReg(Base, AuditMixin):
    """전결 규정 판."""

    __tablename__ = "al_final_reg"
    __change_log__ = True
    # 적용 시작일은 확정 판끼리 유일(2512 확정 = 2512002).
    __table_args__ = (
        Index("uq_al_final_reg_effective_from", "effective_from", unique=True,
              mssql_where=text("status = '2512002'"), sqlite_where=text("status = '2512002'")),
    )
    reg_seq = pk(Int, auto=True)
    reg_rev = req(Int, unique=True)  # 1부터
    reg_name = req(NStr(100))
    status = req(Code)  # 2512
    effective_from = req(D)
    change_reason = req(NStr(500))
    basis_doc_id = opt(Str(50))  # 03의 완료 문서. seed 판은 NULL
    confirmed_by = opt(Int)
    confirmed_at = opt(DT)
    unconfirm_reason = opt(NStr(200))
    superseded_on = opt(D)


class AlFinalRegRow(Base, AuditMixin):
    """전결 규정 행."""

    __tablename__ = "al_final_reg_row"
    __change_log__ = True
    __table_args__ = (Index("ix_al_final_reg_row_reg_form_from", "reg_seq", "form_seq", "amount_from"),)
    reg_seq = pk(Int)
    row_no = pk(SmallInt)  # smallint
    form_seq = req(Int)
    no_amount_yn = flag()
    amount_from = opt(Qty)  # 첫 구간은 0
    amount_to = opt(Qty)  # NULL = 끝없음
    min_duty_cd = req(Code)  # ERP 2005
    delegate_final_yn = flag(True)  # 기본 1
    remark = opt(NStr(200))


class AlDutyRank(Base, AuditMixin):
    """직책 서열. 판을 만들 때 앞 판의 행을 복사한다."""

    __tablename__ = "al_duty_rank"
    __change_log__ = True
    reg_seq = pk(Int)
    duty_cd = pk(Code)  # ERP 2005
    duty_name = req(NStr(30))  # 표시용 사본
    rank_no = req(SmallInt)  # tinyint. 클수록 높다


# ---------------------------------------------------------------- 6.7 즐겨찾는 결재선


class AlFavLine(Base, AuditMixin):
    """즐겨찾는 결재선."""

    __tablename__ = "al_fav_line"
    __table_args__ = (UniqueConstraint("owner_emp_no", "fav_name"),)  # 이름은 주인 안에서 유일
    fav_seq = pk(Int, auto=True)
    owner_emp_no = req(Str(20))
    fav_name = req(NStr(50))
    form_seq = opt(Int)  # NULL = 모든 양식
    stale_yn = flag()
    stale_note = opt(NStr(200))
    use_count = req(Int, default=0)
    last_used_at = opt(DT)


class AlFavLineItem(Base, AuditMixin):
    """즐겨찾는 결재선의 칸."""

    __tablename__ = "al_fav_line_item"
    fav_seq = pk(Int)
    item_no = pk(SmallInt)  # tinyint
    line_kind = req(Code)  # 2506
    target_kind = req(Code)  # 2516 사원·부서
    emp_no = opt(Str(20))
    dept_cd = opt(Str(10))
    saved_label = req(NStr(100))


# ---------------------------------------------------------------- 6.8 부재


class AlAbsence(Base, AuditMixin):
    """부재 설정. 같은 `emp_no`의 예정·진행 행은 기간이 겹칠 수 없다(저장 때 검사)."""

    __tablename__ = "al_absence"
    __change_log__ = True
    __table_args__ = (
        Index("ix_al_absence_emp_from_to", "emp_no", "from_date", "to_date"),
        Index("ix_al_absence_delegate_status", "delegate_emp_no", "status"),
    )
    absence_seq = pk(Int, auto=True)
    emp_no = req(Str(20))
    from_date = req(D)
    to_date = req(D)
    reason_cd = req(Code)  # 2509
    reason_text = opt(NStr(200))
    delegate_emp_no = opt(Str(20))
    set_kind = req(Code)  # 2511
    set_by = req(Int)  # user_seq
    set_reason = opt(NStr(200))
    status = req(Code)  # 2510
    started_at = opt(DT)
    ended_at = opt(DT)
    canceled_by = opt(Int)
    canceled_at = opt(DT)
    cancel_reason = opt(NStr(200))
    declined_at = opt(DT)
    decline_reason = opt(NStr(200))
    check_yn = flag()
    check_reason = opt(NStr(200))


# ---------------------------------------------------------------- 6.9 점검


class AlCheckItem(Base, AuditMixin):
    """결재선 점검 항목."""

    __tablename__ = "al_check_item"
    # 열린 항목(2514 열림 = 2514001) 중 (종류, 대상, 대상 키)가 유일.
    __table_args__ = (
        Index("uq_al_check_item_open", "check_kind", "ref_table", "ref_key", unique=True,
              mssql_where=text("status = '2514001'"), sqlite_where=text("status = '2514001'")),
    )
    check_seq = pk(Int, auto=True)
    found_at = req(DT)
    first_found_at = req(DT)
    check_kind = req(Code)  # 2513
    emp_no = opt(Str(20))
    change_text = opt(NStr(100))
    ref_table = req(Str(30))  # al_absence·al_line_rule_step·al_fav_line·al_duty_rank·fm_seal_grant
    ref_key = req(Str(50))
    summary = req(NStr(300))
    status = req(Code)  # 2514
    handled_by = opt(Int)
    handled_at = opt(DT)
    handle_note = opt(NStr(300))
    source = req(Str(10))  # 조직변동 · 매일점검
