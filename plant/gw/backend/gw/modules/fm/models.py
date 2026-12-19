"""양식·본문 틀·직인(fm) 테이블 — 그룹웨어 02 6.2~6.4절. 10개.

- 공통 칸 `created_by/at`, `updated_by/at`은 `AuditMixin`(02 6.0절).
- 다른 테이블을 가리키는 칸은 정수·문자 칸으로만 두고 외래 키를 걸지 않는다. 02 6.0절이 "외래 키 대신 01의 처리로
  확인한다"고 했고, 01 모델도 같은 방식이다(`sy/models.py` 머리말).
- 코드값 칸의 `# nnnn`은 사용자정의코드 대분류(02 3.1절). 1508·1509는 01의 등급·출처.
- `@audited` 대상(02 6.0절): `fm_form`, `fm_form_scope`, `fm_no_head_hist`, `fm_body_tpl`, `fm_body_part`, `fm_body_field`,
  `fm_seal`, `fm_seal_grant`. 개인 설정 `fm_user_quick_form`과 기록 `fm_seal_use_log`는 붙이지 않는다.
"""

from __future__ import annotations

from sqlalchemy import Index, Numeric, UniqueConstraint, text

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Char, Code, D, DT, Int, NStr, SmallInt, Str

from ...db import Base
from ..cols import flag, opt, pk, req

# ---------------------------------------------------------------- 6.2 양식


class FmForm(Base, AuditMixin):
    """양식."""

    __tablename__ = "fm_form"
    __change_log__ = True
    __table_args__ = (Index("ix_fm_form_kind_use_sort", "form_kind", "use_yn", "sort_order"),)
    form_seq = pk(Int, auto=True)
    form_cd = req(Str(20), unique=True)  # 저장 뒤 바꿀 수 없다
    form_name = req(NStr(50))
    form_kind = req(Code)  # 2501 일반·연동. 저장 뒤 바꿀 수 없다
    doc_type = req(Code)  # 2502 BASIC
    use_yn = flag()
    phase = req(SmallInt)  # tinyint 1·2
    tpl_seq = req(Int)  # fm_body_tpl(지금 판)
    no_head = req(Str(10), unique=True)  # 모든 양식과 fm_no_head_hist에서 유일(후자는 처리가 지킨다)
    default_grade = req(Code)  # 1508
    retain_years = opt(SmallInt)  # tinyint. NULL이면 sy.doc_retain_years, 99 = 영구
    title_tpl = req(NStr(200))
    title_editable = flag()
    edit_scope = req(Code)  # 2505
    amount_src = opt(Str(40))
    allow_copy = flag()
    draft_all = flag()
    quick_yn = flag()
    quick_order = opt(SmallInt)  # tinyint
    guide_text = opt(NStr(1000))
    seal_seq = opt(Int)  # fm_seal. 일반 양식만
    sort_order = req(Int)
    remark = opt(NStr(200))


class FmFormScope(Base, AuditMixin):
    """양식 사용 범위. `draft_all` = 0인 양식에만 쓴다."""

    __tablename__ = "fm_form_scope"
    __change_log__ = True
    form_seq = pk(Int)
    dept_cd = pk(Str(10))
    include_sub = flag()  # 아래 부서 포함


class FmNoHeadHist(Base, AuditMixin):
    """번호 머리 이력. 양식을 만들 때 첫 행이 생긴다."""

    __tablename__ = "fm_no_head_hist"
    __change_log__ = True
    hist_seq = pk(Int, auto=True)
    form_seq = req(Int)
    no_head = req(Str(10))  # 쓰던 머리. 다른 양식이 다시 쓸 수 없다
    valid_from = req(D)
    valid_to = opt(D)  # NULL = 지금 머리
    reason = req(NStr(200))
    changed_by = req(Int)  # user_seq


class FmUserQuickForm(Base, AuditMixin):
    """개인 자주 쓰는 양식. 사람마다 `fm.quick_max`개까지."""

    __tablename__ = "fm_user_quick_form"
    user_seq = pk(Int)  # sy_user
    form_seq = pk(Int)
    sort_order = req(SmallInt)  # tinyint


# ---------------------------------------------------------------- 6.3 본문 틀


class FmBodyTpl(Base, AuditMixin):
    """본문 틀. 판마다 한 행. `fm_form.tpl_seq`는 지금 판을 가리킨다."""

    __tablename__ = "fm_body_tpl"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("tpl_cd", "tpl_rev"),)
    tpl_seq = pk(Int, auto=True)
    tpl_cd = req(Str(30))
    tpl_rev = req(Int)  # 1부터
    tpl_name = req(NStr(50))
    tpl_kind = req(Code)  # 2501
    current_yn = flag()  # 같은 tpl_cd에서 하나(처리가 지킨다)
    use_yn = flag()
    remark = opt(NStr(200))


class FmBodyPart(Base, AuditMixin):
    """본문 조각."""

    __tablename__ = "fm_body_part"
    __change_log__ = True
    tpl_seq = pk(Int)
    part_no = pk(SmallInt)  # tinyint
    part_kind = req(Code)  # 2503
    part_title = opt(NStr(50))
    src = req(Str(4))  # 입력 · ERP
    required_yn = flag()
    head_cols = opt(SmallInt)  # tinyint. 머리표 한 줄 칸 수
    row_min = opt(SmallInt)
    row_max = opt(SmallInt)  # <= fm.spec_row_max
    sum_yn = flag()
    help_text = opt(NStr(200))


class FmBodyField(Base, AuditMixin):
    """입력 칸. `src` = 입력인 조각에만 있다."""

    __tablename__ = "fm_body_field"
    __change_log__ = True
    tpl_seq = pk(Int)
    part_no = pk(SmallInt)  # tinyint
    field_no = pk(SmallInt)  # tinyint
    field_key = req(Str(30))  # 조각 안에서 유일(처리가 지킨다)
    label = req(NStr(30))
    field_type = req(Code)  # 2504
    required_yn = flag()
    max_len = opt(SmallInt)
    decimals = opt(SmallInt)  # tinyint
    code_major = opt(Char(4))  # 형식 코드의 대분류
    sum_yn = flag()
    calc_expr = opt(Str(100))
    amount_yn = flag()  # 틀 안에서 하나
    width = opt(SmallInt)  # tinyint. %
    default_value = opt(NStr(100))
    help_text = opt(NStr(200))


# ---------------------------------------------------------------- 6.4 직인


class FmSeal(Base, AuditMixin):
    """직인."""

    __tablename__ = "fm_seal"
    __change_log__ = True
    seal_seq = pk(Int, auto=True)
    seal_cd = req(Str(20), unique=True)
    seal_name = req(NStr(50))
    attach_group_seq = req(Int)  # sy_attach_group. 등급 대외비
    image_serl = req(Int)  # 지금 이미지 파일 순번
    image_hash = req(Char(64))
    width_mm = req(Numeric(5, 1))
    height_mm = req(Numeric(5, 1))
    position = req(Str(10))  # 문서끝 · 결재란옆
    custodian_emp_no = req(Str(20))
    valid_from = req(D)
    valid_to = opt(D)
    use_yn = flag()
    remark = opt(NStr(200))


class FmSealGrant(Base, AuditMixin):
    """직인 사용 허용."""

    __tablename__ = "fm_seal_grant"
    __change_log__ = True
    grant_seq = pk(Int, auto=True)
    seal_seq = req(Int)
    grant_kind = req(Code)  # 2517 권한그룹·사원
    group_cd = opt(Str(20))  # sy_user_group.group_cd
    emp_no = opt(Str(20))
    valid_to = opt(D)
    reason = req(NStr(200))
    granted_by = req(Int)  # user_seq
    granted_at = req(DT)
    revoked_by = opt(Int)
    revoked_at = opt(DT)
    revoke_reason = opt(NStr(200))


class FmSealUseLog(Base, AuditMixin):
    """직인 사용 기록. 넣기·읽기만. 정리하지 않는다."""

    __tablename__ = "fm_seal_use_log"
    # 거부 건은 use_no가 NULL이므로 NULL이 아닌 값에만 유일(SQL Server의 유일 제약은 NULL 하나만 허용).
    __table_args__ = (
        Index("uq_fm_seal_use_log_use_no", "use_no", unique=True,
              mssql_where=text("use_no IS NOT NULL"), sqlite_where=text("use_no IS NOT NULL")),
        Index("ix_fm_seal_use_log_seal_used", "seal_seq", "used_at"),
        Index("ix_fm_seal_use_log_doc_id", "doc_id"),
    )
    use_seq = pk(BigId, auto=True)
    use_no = opt(Str(20))  # SEAL-2026-0001
    used_at = req(DT)
    seal_seq = req(Int)
    image_hash = req(Char(64))
    doc_id = req(Str(50))  # 03
    doc_no = opt(Str(30))
    form_seq = req(Int)
    user_seq = req(Int)
    reason = opt(NStr(200))
    result = req(Code)  # 2518 출력·거부
    deny_reason = opt(NStr(200))
    output_hash = opt(Char(64))
    client_ip = req(Str(45))
