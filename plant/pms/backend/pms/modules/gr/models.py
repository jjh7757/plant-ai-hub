"""게이트와 품질(gr·is·rk·dv) 테이블 17개 — PMS 설계서 04 6절. 컬럼 이름·형식·색인은 설계서 그대로다.

- 게이트 6(`gr_check_tmpl`, `gr_gate`, `gr_review`, `gr_check`, `gr_condition`, `gr_gate_hist`), 이슈 2(`is_issue`, `is_hist`),
  리스크 2(`rk_risk`, `rk_risk_hist`), 산출물·첨부 7(`dv_kind`, `dv_doc`, `dv_file`, `dv_file_ver`, `dv_acl`, `dv_comment`,
  `dv_download_log`).
- 공통 컬럼(6절 머리말): 모든 테이블에 `created_by`·`created_at`·`updated_by`·`updated_at`(`AuditMixin`). 예외는 `dv_download_log` 하나로,
  공통 컬럼을 두지 않는다(고치지도 지우지도 않는 기록). `company_seq`·`biz_unit_seq`는 없고 `__change_log__`도 켜지 않는다.
- 코드값 칸(`…_cd`, `char(7)`)은 `sy_code.code_cd`를 가리킨다(괄호 안은 3.1절 대분류).
- 이 모듈 안의 테이블끼리는 외래 키를 건다. 다른 모듈의 테이블(`sy_user`, `sy_dept`, `pj_project`, `wb_task`, `wb_stage`, `mf_unit`,
  `mf_ncr` …)을 가리키는 칸은 외래 키 없이 정수 칸만 둔다(모듈을 따로 만들 수 있게 한다).
- `gr_gate` ↔ `is_issue`, `gr_gate` ↔ `dv_doc`는 서로 가리킨다. 게이트 쪽(`delay_issue_seq`, `report_doc_seq`)의 외래 키를
  `use_alter`로 나중에 건다(스키마를 만들고 지울 때 순서가 풀리게 한다).
- 설계서가 기본값을 적지 않은 칸의 기본값(0, 꺼짐 등)은 이 파일이 정했다(04 12절).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Bit, Char, Code, D, DT, Int, NStr, NText, SmallInt

from ...db import Base


def code_col(*, nullable: bool = False, **kw):
    """코드값 칸(`char(7)`): `sy_code.code_cd`를 가리킨다."""
    return mapped_column(Code, ForeignKey("sy_code.code_cd"), nullable=nullable, **kw)


def pk():
    return mapped_column(Int, primary_key=True, autoincrement=True)


# ---------------------------------------------------------------- 6.5 산출물 종류 (다른 표가 가리키므로 먼저)


class DvKind(Base, AuditMixin):
    __tablename__ = "dv_kind"
    kind_seq: Mapped[int] = pk()
    kind_name: Mapped[str] = mapped_column(NStr(100), unique=True)  # 회사 안에서 유일
    stage_seq: Mapped[int | None] = mapped_column(Int)  # 권장 STAGE. 02 `wb_stage`. 비우면 모든 STAGE
    def_sec_grade: Mapped[str] = code_col()  # 기본 등급 (1008)
    def_data_origin: Mapped[str] = code_col()  # 기본 출처 (1009)
    need_eval: Mapped[bool] = mapped_column(Bit, default=False)  # 평가 대상
    allow_ext: Mapped[str | None] = mapped_column(NStr(200))  # 허용 확장자, 쉼표 구분. 비우면 설정값
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    is_used: Mapped[bool] = mapped_column(Bit, default=True)


# ---------------------------------------------------------------- 6.2 게이트


class GrCheckTmpl(Base, AuditMixin):
    """게이트 점검 기준(3.3절). 게이트가 처음 만들어질 때 `gr_check`(차수 0)로 복사한다."""

    __tablename__ = "gr_check_tmpl"
    tmpl_seq: Mapped[int] = pk()
    # 02 `wb_stage`. seed 때 02의 표가 없었으면 비어 있을 수 있다(04 12절).
    stage_seq: Mapped[int | None] = mapped_column(Int)
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    area_cd: Mapped[str] = code_col()  # 평가 영역 (4004)
    item_name: Mapped[str] = mapped_column(NStr(200))
    criteria: Mapped[str | None] = mapped_column(NStr(500))
    ref_src: Mapped[str] = mapped_column(NStr(10), default="NONE")  # NONE, PROC, NCR, COST, ISSUE, RISK, DELIV
    is_required: Mapped[bool] = mapped_column(Bit, default=False)
    is_used: Mapped[bool] = mapped_column(Bit, default=True)


class GrGate(Base, AuditMixin):
    __tablename__ = "gr_gate"
    __table_args__ = (
        # stage_seq는 프로젝트 안에서 유일(무효 행 제외)
        Index("uq_gr_gate_pjt_stage", "pjt_seq", "stage_seq", unique=True,
              mssql_where=text("is_void = 0"), sqlite_where=text("is_void = 0")),
    )
    gate_seq: Mapped[int] = pk()
    pjt_seq: Mapped[int] = mapped_column(Int)  # 02 `pj_project`
    stage_seq: Mapped[int] = mapped_column(Int)  # 02 `wb_stage`
    gate_no: Mapped[int] = mapped_column(Int)  # `wb_stage.stage_order` 사본. 판정 순서
    gate_code: Mapped[str] = mapped_column(NStr(10))  # `wb_stage.gate_code` 사본(예 `GR4`)
    gate_name: Mapped[str] = mapped_column(NStr(100))  # `wb_stage.gate_name` 사본(예 `제작 점검`)
    stage_task_seq: Mapped[int | None] = mapped_column(Int)  # 02 `wb_task`의 STAGE 행
    gate_task_seq: Mapped[int | None] = mapped_column(Int)  # 02 `wb_task`의 게이트 작업(STAGE의 마지막 Key 작업)
    status_cd: Mapped[str] = code_col()  # (4001)
    in_review: Mapped[bool] = mapped_column(Bit, default=False)  # `심사중`: 현재 차수가 `요청`이면 1
    cur_review_no: Mapped[int] = mapped_column(Int, default=0)  # 0 = 요청 전
    approver_user_seq: Mapped[int | None] = mapped_column(Int)  # 비우면 프로젝트 PMO를 그때그때 읽는다(7.1절)
    checker_user_seq: Mapped[int | None] = mapped_column(Int)  # 비우면 승인자
    decided_on: Mapped[date | None] = mapped_column(D)
    decided_by: Mapped[int | None] = mapped_column(Int)
    overall_opinion: Mapped[str | None] = mapped_column(NStr(2000))
    area_result: Mapped[str] = mapped_column(Char(5), default="NNNNN")  # 영역 순서대로 `P`/`A`/`F`/`N`
    cnt_pass: Mapped[int] = mapped_column(Int, default=0)
    cnt_partial: Mapped[int] = mapped_column(Int, default=0)
    cnt_fail: Mapped[int] = mapped_column(Int, default=0)
    cnt_none: Mapped[int] = mapped_column(Int, default=0)
    report_doc_seq: Mapped[int | None] = mapped_column(
        Int, ForeignKey("dv_doc.doc_seq", use_alter=True, name="fk_gr_gate_report_doc_seq_dv_doc"))  # 심사 보고서 산출물 글
    delay_issue_seq: Mapped[int | None] = mapped_column(
        Int, ForeignKey("is_issue.issue_seq", use_alter=True, name="fk_gr_gate_delay_issue_seq_is_issue"))  # 게이트 지연 이슈
    is_void: Mapped[bool] = mapped_column(Bit, default=False)  # STAGE가 WBS에서 빠짐


class GrReview(Base, AuditMixin):
    __tablename__ = "gr_review"
    review_seq: Mapped[int] = pk()
    gate_seq: Mapped[int] = mapped_column(Int, ForeignKey("gr_gate.gate_seq"))
    review_no: Mapped[int] = mapped_column(Int)  # 게이트 안에서 1부터
    status_cd: Mapped[str] = code_col()  # 진행상태 (4002)
    req_at: Mapped[datetime | None] = mapped_column(DT)  # 승인요청일
    req_by: Mapped[int | None] = mapped_column(Int)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 요청자의 그날 부서
    req_opinion: Mapped[str | None] = mapped_column(NStr(2000))
    report_file_ver_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("dv_file_ver.file_ver_seq"))  # 요청 때의 보고서 버전
    approver_user_seq: Mapped[int | None] = mapped_column(Int)  # 요청 때 고정
    decided_on: Mapped[date | None] = mapped_column(D)
    decided_at: Mapped[datetime | None] = mapped_column(DT)
    decision_opinion: Mapped[str | None] = mapped_column(NStr(2000))  # 반려 사유 포함
    snap_pass: Mapped[int] = mapped_column(Int, default=0)  # 요청 때의 점검 결과 사본
    snap_partial: Mapped[int] = mapped_column(Int, default=0)
    snap_fail: Mapped[int] = mapped_column(Int, default=0)
    snap_none: Mapped[int] = mapped_column(Int, default=0)
    warn_text: Mapped[str | None] = mapped_column(NStr(1000))  # 요청 때 경고 문장


class GrCheck(Base, AuditMixin):
    __tablename__ = "gr_check"
    check_seq: Mapped[int] = pk()
    gate_seq: Mapped[int] = mapped_column(Int, ForeignKey("gr_gate.gate_seq"))
    review_no: Mapped[int] = mapped_column(Int, default=0)  # 0 = 요청 전 준비 중
    kind_cd: Mapped[str] = code_col()  # (4005) 점검 대상 작업 / 체크리스트
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    task_seq: Mapped[int | None] = mapped_column(Int)  # 점검 대상 작업일 때. 02 `wb_task`
    tmpl_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("gr_check_tmpl.tmpl_seq"))  # 기준에서 복사했을 때
    area_cd: Mapped[str] = code_col()  # (4004). 작업 행은 `산출물`
    item_name: Mapped[str] = mapped_column(NStr(200))  # 작업 행은 작업명 사본
    criteria: Mapped[str | None] = mapped_column(NStr(500))
    ref_src: Mapped[str | None] = mapped_column(NStr(10))
    ref_value: Mapped[str | None] = mapped_column(NStr(500))  # 요청 때의 값을 저장
    is_required: Mapped[bool] = mapped_column(Bit, default=False)
    suggest_cd: Mapped[str | None] = code_col(nullable=True)  # (4003) 제안
    result_cd: Mapped[str | None] = code_col(nullable=True)  # (4003). 비면 미점검
    opinion: Mapped[str | None] = mapped_column(NStr(1000))
    checked_by: Mapped[int | None] = mapped_column(Int)
    checked_at: Mapped[datetime | None] = mapped_column(DT)
    is_user_added: Mapped[bool] = mapped_column(Bit, default=False)  # PM이 게이트에서 더한 항목


class GrCondition(Base, AuditMixin):
    __tablename__ = "gr_condition"
    cond_seq: Mapped[int] = pk()
    gate_seq: Mapped[int] = mapped_column(Int, ForeignKey("gr_gate.gate_seq"))
    review_no: Mapped[int] = mapped_column(Int)  # 조건을 단 차수
    sort_no: Mapped[int] = mapped_column(Int, default=0)
    cond_text: Mapped[str] = mapped_column(NStr(1000))
    owner_user_seq: Mapped[int | None] = mapped_column(Int)
    due_date: Mapped[date | None] = mapped_column(D)
    status_cd: Mapped[str] = code_col()  # (4006)
    done_text: Mapped[str | None] = mapped_column(NStr(2000))
    done_on: Mapped[date | None] = mapped_column(D)
    confirmed_by: Mapped[int | None] = mapped_column(Int)
    confirmed_on: Mapped[date | None] = mapped_column(D)
    overdue_issue_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("is_issue.issue_seq"))  # 기한경과로 만든 이슈


class GrGateHist(Base, AuditMixin):
    """게이트 처리 이력. 화면에서 고치거나 지울 수 없다(8.4절)."""

    __tablename__ = "gr_gate_hist"
    hist_seq: Mapped[int] = pk()
    gate_seq: Mapped[int] = mapped_column(Int, ForeignKey("gr_gate.gate_seq"))
    review_no: Mapped[int] = mapped_column(Int, default=0)
    # CREATE, OPEN, REQUEST, WITHDRAW, PASS, COND_PASS, REJECT, SKIP, UNDO(2차), COND_DONE, COND_CONFIRM, COND_RETURN,
    # COND_OVERDUE, VOID, REPORT
    action: Mapped[str] = mapped_column(NStr(20))
    from_status_cd: Mapped[str | None] = code_col(nullable=True)
    to_status_cd: Mapped[str | None] = code_col(nullable=True)
    opinion: Mapped[str | None] = mapped_column(NStr(2000))
    acted_by: Mapped[int | None] = mapped_column(Int)  # 배치면 비움
    acted_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.3 이슈


class IsIssue(Base, AuditMixin):
    __tablename__ = "is_issue"
    __table_args__ = (
        Index("uq_is_issue_pjt_no", "pjt_seq", "issue_no", unique=True),
        Index("ix_is_issue_src", "pjt_seq", "src_cd", "src_key", "is_src_open"),
        Index("ix_is_issue_blocker", "blocker_gate_seq", "status_cd"),
    )
    issue_seq: Mapped[int] = pk()
    pjt_seq: Mapped[int] = mapped_column(Int)
    issue_no: Mapped[int] = mapped_column(Int)  # 프로젝트 안 일련번호. 화면은 `I-` + 3자리
    task_seq: Mapped[int | None] = mapped_column(Int)  # 02 `wb_task`
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 05 `mf_unit`
    type_cd: Mapped[str] = code_col()  # 이슈 구분 (4012)
    severity_cd: Mapped[str] = code_col()  # 심각도 (4013)
    title: Mapped[str] = mapped_column(NStr(200))  # `[구분]` 머리말은 저장하지 않는다
    content: Mapped[str | None] = mapped_column(NText)
    raised_by: Mapped[int] = mapped_column(Int)  # 자동 이슈는 `SYSTEM`
    raised_on: Mapped[date] = mapped_column(D)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 제기자의 그날 부서. 자동 이슈는 비움
    status_cd: Mapped[str] = code_col()  # (4011)
    prev_status_cd: Mapped[str | None] = code_col(nullable=True)  # 홀드 해제 때 돌아갈 상태
    action_user_seq: Mapped[int | None] = mapped_column(Int)  # 조치자
    want_date: Mapped[date | None] = mapped_column(D)  # 조치희망일
    action_plan: Mapped[str | None] = mapped_column(NText)
    action_done_on: Mapped[date | None] = mapped_column(D)
    action_text: Mapped[str | None] = mapped_column(NText)
    action_dept_seq: Mapped[int | None] = mapped_column(Int)  # [조치완료] 때 조치자의 그날 부서
    closed_on: Mapped[date | None] = mapped_column(D)  # 종료·취소
    close_reason: Mapped[str | None] = mapped_column(NStr(1000))
    src_cd: Mapped[str] = code_col()  # 원천 (4014)
    src_key: Mapped[str | None] = mapped_column(NStr(50))  # 원천 키. 직접 등록은 비움
    is_src_open: Mapped[bool] = mapped_column(Bit, default=False)  # 원천이 아직 풀리지 않았는지
    delay_days: Mapped[int | None] = mapped_column(Int)  # 지연일수
    is_gr_blocker: Mapped[bool] = mapped_column(Bit, default=False)
    blocker_gate_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("gr_gate.gate_seq"))  # 대상 게이트
    sec_grade: Mapped[str] = code_col()  # 등급. 프로젝트 값 이상 (1008)
    data_origin: Mapped[str] = code_col()  # 출처 (1009)


class IsHist(Base, AuditMixin):
    """이슈 처리 이력. 화면에서 고치거나 지울 수 없다(8.4절)."""

    __tablename__ = "is_hist"
    hist_seq: Mapped[int] = pk()
    issue_seq: Mapped[int] = mapped_column(Int, ForeignKey("is_issue.issue_seq"))
    # CREATE, UPDATE, START, DONE, CLOSE, AUTO_CLOSE, REOPEN, CANCEL, HOLD, RELEASE, BLOCKER_ON, BLOCKER_OFF, ASSIGN,
    # DELAY_UPD, SRC_UPDATE, SRC_CLEAR, SRC_REOPEN
    action: Mapped[str] = mapped_column(NStr(20))
    from_status_cd: Mapped[str | None] = code_col(nullable=True)
    to_status_cd: Mapped[str | None] = code_col(nullable=True)
    note: Mapped[str | None] = mapped_column(NStr(2000))
    acted_by: Mapped[int | None] = mapped_column(Int)  # 비우면 시스템
    acted_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.4 리스크


class RkRisk(Base, AuditMixin):
    __tablename__ = "rk_risk"
    risk_seq: Mapped[int] = pk()
    pjt_seq: Mapped[int] = mapped_column(Int)
    risk_no: Mapped[int] = mapped_column(Int)  # 화면은 `R-` + 3자리
    class_cd: Mapped[str] = code_col()  # 분류 (4021)
    title: Mapped[str] = mapped_column(NStr(200))
    content: Mapped[str | None] = mapped_column(NText)
    trigger_text: Mapped[str | None] = mapped_column(NStr(1000))  # 발생 조건
    task_seq: Mapped[int | None] = mapped_column(Int)  # 식별 작업. 02 `wb_task`
    unit_seq: Mapped[int | None] = mapped_column(Int)  # 05 `mf_unit`
    prob: Mapped[int] = mapped_column(SmallInt)  # 발생 1~3 (4022)
    impact: Mapped[int] = mapped_column(SmallInt)  # 영향 1~3 (4022)
    score: Mapped[int] = mapped_column(SmallInt)  # 위험도 = prob × impact. 저장 때 계산
    response_cd: Mapped[str | None] = code_col(nullable=True)  # 대처 (4023)
    response_plan: Mapped[str | None] = mapped_column(NText)
    owner_user_seq: Mapped[int | None] = mapped_column(Int)  # 담당
    due_date: Mapped[date | None] = mapped_column(D)  # 대응 기한
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 식별자의 그날 부서
    is_shared: Mapped[bool] = mapped_column(Bit, default=False)  # 전사 공유
    status_cd: Mapped[str] = code_col()  # (4024)
    identified_on: Mapped[date] = mapped_column(D)  # 식별일. 식별자는 `created_by`
    resolved_on: Mapped[date | None] = mapped_column(D)
    resolve_text: Mapped[str | None] = mapped_column(NStr(2000))
    issue_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("is_issue.issue_seq"))  # 연결 이슈


class RkRiskHist(Base, AuditMixin):
    """리스크 재평가 이력. 화면에서 고치거나 지울 수 없다(8.4절)."""

    __tablename__ = "rk_risk_hist"
    hist_seq: Mapped[int] = pk()
    risk_seq: Mapped[int] = mapped_column(Int, ForeignKey("rk_risk.risk_seq"))
    # CREATE, REASSESS, TO_ISSUE, RESOLVE, AUTO_RESOLVE, BACK_TO_MANAGE, REOPEN
    action: Mapped[str] = mapped_column(NStr(20))
    prob: Mapped[int | None] = mapped_column(SmallInt)  # 동작 뒤의 값
    impact: Mapped[int | None] = mapped_column(SmallInt)
    score: Mapped[int | None] = mapped_column(SmallInt)
    response_cd: Mapped[str | None] = code_col(nullable=True)
    status_cd: Mapped[str | None] = code_col(nullable=True)
    note: Mapped[str | None] = mapped_column(NStr(1000))
    acted_by: Mapped[int | None] = mapped_column(Int)
    acted_at: Mapped[datetime | None] = mapped_column(DT)


# ---------------------------------------------------------------- 6.5 산출물과 첨부 저장소


class DvDoc(Base, AuditMixin):
    """산출물 글. 파일 여러 개, 파일마다 버전이 쌓인다(4.5절)."""

    __tablename__ = "dv_doc"
    doc_seq: Mapped[int] = pk()
    pjt_seq: Mapped[int] = mapped_column(Int)
    task_seq: Mapped[int | None] = mapped_column(Int)  # 02 `wb_task`. 비우면 프로젝트 공통
    kind_seq: Mapped[int] = mapped_column(Int, ForeignKey("dv_kind.kind_seq"))
    is_required: Mapped[bool] = mapped_column(Bit, default=False)  # 필수산출물(7.9절)
    title: Mapped[str] = mapped_column(NStr(200))
    content: Mapped[str | None] = mapped_column(NText)
    eval_cd: Mapped[str | None] = code_col(nullable=True)  # (4031). 평가 대상이 아니면 비움
    eval_opinion: Mapped[str | None] = mapped_column(NStr(1000))
    eval_by: Mapped[int | None] = mapped_column(Int)
    eval_at: Mapped[datetime | None] = mapped_column(DT)
    file_cnt: Mapped[int] = mapped_column(Int, default=0)  # 지우지 않은 파일 수
    last_ver_at: Mapped[datetime | None] = mapped_column(DT)  # 마지막 파일·버전 등록 시각
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 등록자의 그날 부서
    gate_seq: Mapped[int | None] = mapped_column(Int, ForeignKey("gr_gate.gate_seq"))  # 게이트 심사 보고서 글이면 그 게이트
    sec_grade: Mapped[str] = code_col()  # (1008)
    data_origin: Mapped[str] = code_col()  # (1009)
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)  # 화면에서만 지움


class DvFile(Base, AuditMixin):
    """PMS의 모든 첨부(개요 5.6절). 산출물의 파일만 버전이 늘고, 나머지 주인의 파일은 `v1` 하나다."""

    __tablename__ = "dv_file"
    file_seq: Mapped[int] = pk()
    owner_kind_cd: Mapped[str] = code_col()  # 첨부 주인 종류 (4032)
    owner_key: Mapped[str] = mapped_column(NStr(50))  # 주인 키
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 권한 검사용. 가이드 문서(템플릿 소속)만 비운다
    file_name: Mapped[str] = mapped_column(NStr(260))  # 올린 이름
    cur_ver_no: Mapped[int] = mapped_column(Int, default=1)
    sec_grade: Mapped[str] = code_col()  # 주인의 등급 사본 (1008)
    data_origin: Mapped[str] = code_col()  # (1009)
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)


class DvFileVer(Base, AuditMixin):
    __tablename__ = "dv_file_ver"
    file_ver_seq: Mapped[int] = pk()
    file_seq: Mapped[int] = mapped_column(Int, ForeignKey("dv_file.file_seq"))
    ver_no: Mapped[int] = mapped_column(Int)  # 1부터. 화면 `v1`
    store_key: Mapped[str | None] = mapped_column(NStr(100))  # 저장소 안의 위치(7.13절). 사용자에게 보이지 않는다
    size_bytes: Mapped[int] = mapped_column(BigId, default=0)
    sha256: Mapped[str | None] = mapped_column(Char(64))  # 올릴 때 계산. 내려받을 때 대조
    content_type: Mapped[str | None] = mapped_column(NStr(100))
    ver_memo: Mapped[str | None] = mapped_column(NStr(500))
    restored_from_ver: Mapped[int | None] = mapped_column(Int)  # 복원으로 만든 버전이면 원 버전 번호
    uploaded_by: Mapped[int | None] = mapped_column(Int)
    uploaded_at: Mapped[datetime | None] = mapped_column(DT)
    act_dept_seq: Mapped[int | None] = mapped_column(Int)  # 등록자의 그날 부서


class DvAcl(Base, AuditMixin):
    """통제기술 산출물 열람 지정."""

    __tablename__ = "dv_acl"
    doc_seq: Mapped[int] = mapped_column(Int, ForeignKey("dv_doc.doc_seq"), primary_key=True, autoincrement=False)
    user_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=False)  # 열람 지정
    granted_by: Mapped[int | None] = mapped_column(Int)
    granted_at: Mapped[datetime | None] = mapped_column(DT)


class DvComment(Base, AuditMixin):
    """댓글. 작성자·일시는 공통 컬럼이다."""

    __tablename__ = "dv_comment"
    comment_seq: Mapped[int] = pk()
    owner_kind: Mapped[str] = mapped_column(NStr(10))  # DVDOC(산출물), ISSUE(이슈). 02·03이 쓰면 TASK(작업)
    owner_key: Mapped[str] = mapped_column(NStr(50))
    pjt_seq: Mapped[int | None] = mapped_column(Int)  # 권한 검사용
    body: Mapped[str] = mapped_column(NStr(4000))
    is_deleted: Mapped[bool] = mapped_column(Bit, default=False)


class DvDownloadLog(Base):
    """내려받기 기록. 공통 컬럼을 두지 않는 유일한 표다. 고치지도 지우지도 않는다(보관 기간이 지난 행은 01의 정리 배치가 지운다)."""

    __tablename__ = "dv_download_log"
    log_seq: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    file_ver_seq: Mapped[int] = mapped_column(Int, ForeignKey("dv_file_ver.file_ver_seq"))
    pjt_seq: Mapped[int | None] = mapped_column(Int)
    user_seq: Mapped[int | None] = mapped_column(Int)
    down_at: Mapped[datetime] = mapped_column(DT)
    via: Mapped[str] = mapped_column(NStr(10), default="SINGLE")  # SINGLE, BULK(일괄), PREVIEW
    reason: Mapped[str | None] = mapped_column(NStr(500))  # 대외비 이상 일괄 다운로드 때 받은 글
    client_ip: Mapped[str | None] = mapped_column(NStr(45))
    sec_grade: Mapped[str | None] = code_col(nullable=True)  # 그때의 등급
