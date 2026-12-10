"""용접관리(wd) 테이블 — MES 04 6.2~6.6절. 26개.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(01 모델과 같다).
- 설계서 표에 "NULL"이 적히지 않은 칸은 NOT NULL이다. 문자 칸은 기본값 빈 글, 비트 칸은 기본값 0이다.
- 6.0절 "@audited" 대상(`wd_pno_map`, `wd_joint_type`, `wd_joint_type_nde`, `wd_consumable`, `wd_welder`)은 `__change_log__ = True`.
- `wd_weld`의 고유 (`joint_seq`, `repair_rev`)는 "상태가 `취소`가 아닌 것"만이라 DB 제약으로 걸지 못한다
  (코드값을 모델이 모른다). 일반 색인만 두고 용접 기록 저장 처리가 지킨다.
"""

from __future__ import annotations

from sqlalchemy import Index, Numeric, UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Bit, Char, Code, D, DT, Int, NStr, NText, Qty, Str

from ...db import Base
from ..cols import flag, opt, pk, req

D92 = Numeric(9, 2)  # 치수(mm)
D52 = Numeric(5, 2)
D51 = Numeric(5, 1)
D71 = Numeric(7, 1)


def txt(n: int):
    """NOT NULL 글 칸."""
    return req(NStr(n), default="")


# ---------------------------------------------------------------- 6.2 WPS·PQR·P번호


class WdPnoMap(Base, AuditMixin):
    """재질과 P번호."""

    __tablename__ = "wd_pno_map"
    __change_log__ = True
    pno_seq = pk(Int, auto=True)
    material = req(NStr(100), unique=True)  # 01 md_item.material과 같은 글
    spec_text = req(NStr(100))
    p_no = req(Str(5))  # 1, 5A
    group_no = opt(Str(5))
    use_yn = flag(True)
    remark = txt(200)


class WdPqr(Base, AuditMixin):
    """절차인정기록."""

    __tablename__ = "wd_pqr"
    pqr_seq = pk(Int, auto=True)
    pqr_no = req(Str(30), unique=True)
    test_date = req(D)
    processes = req(Str(50))  # 4501 소분류 이름을 +로 이음
    base_spec_a = req(NStr(100))
    base_spec_b = req(NStr(100))
    p_no_a = req(Str(5))
    p_no_b = req(Str(5))
    thk_mm = req(D92)
    od_mm = opt(D92)
    filler_class = req(NStr(50))
    f_no = opt(Str(5))
    a_no = opt(Str(5))
    position = opt(Str(10))
    preheat_c = opt(Int)
    interpass_c = opt(Int)
    pwht_text = opt(NStr(200))
    gas_text = opt(NStr(200))
    electrical_text = opt(NStr(200))
    test_summary = req(NStr(1000))
    witness = opt(NStr(100))
    test_org = opt(NStr(100))
    status = req(Code)  # 1510 (작성·승인·폐지)
    certified_by = opt(Int)
    certified_at = opt(DT)
    attach_group_seq = req(Int)
    sec_grade = req(Code)  # 1511 기본 대외비
    data_origin = req(Code)  # 1512 기본 자사
    remark = opt(NStr(200))


class WdWps(Base, AuditMixin):
    """용접절차서."""

    __tablename__ = "wd_wps"
    wps_seq = pk(Int, auto=True)
    wps_no = req(Str(30), unique=True)
    title = req(NStr(200))
    current_rev_seq = opt(Int)
    use_yn = flag(True)
    remark = txt(200)


class WdWpsRev(Base, AuditMixin):
    """WPS 개정."""

    __tablename__ = "wd_wps_rev"
    __table_args__ = (UniqueConstraint("wps_seq", "rev_no"),)
    wps_rev_seq = pk(Int, auto=True)
    wps_seq = req(Int)
    rev_no = req(Str(5))
    status = req(Code)  # 1510
    effective_date = opt(D)
    abolished_date = opt(D)
    processes = req(Str(50))
    joint_design = req(NStr(200))
    positions = req(Str(50))
    backing = opt(NStr(50))
    gas_text = opt(NStr(200))
    purge_required = flag()
    electrical_text = opt(NStr(200))
    technique = opt(NStr(500))
    change_summary = opt(NStr(500))
    written_by = req(Int)
    written_at = req(DT)
    approved_by = opt(Int)
    approved_at = opt(DT)
    attach_group_seq = req(Int)
    sec_grade = req(Code)  # 기본 사내
    data_origin = req(Code)


class WdWpsCombo(Base, AuditMixin):
    """WPS 적용 조합."""

    __tablename__ = "wd_wps_combo"
    __table_args__ = (UniqueConstraint("wps_rev_seq", "combo_no"),)
    combo_seq = pk(Int, auto=True)
    wps_rev_seq = req(Int)
    combo_no = req(Int)
    p_no_a = req(Str(5))
    p_no_b = req(Str(5))
    thk_min_mm = req(D92)
    thk_max_mm = req(D92)
    od_min_mm = opt(D92)
    filler_spec = req(Str(20))
    filler_class = req(Str(30))
    f_no = req(Str(5))
    a_no = opt(Str(5))
    preheat_min_c = req(Int)
    interpass_max_c = req(Int)
    pwht_req = flag()
    pwht_temp_min_c = opt(Int)
    pwht_temp_max_c = opt(Int)
    pwht_hold_min = opt(Int)
    pwht_rate_from_c = opt(Int)
    pwht_heat_rate_max = opt(Int)
    pwht_cool_rate_max = opt(Int)
    pwht_load_max_c = opt(Int)
    pwht_note = opt(NStr(200))
    pqr_seq = req(Int)
    remark = opt(NStr(200))


class WdWpsLayer(Base, AuditMixin):
    """WPS 층. 같은 개정에 같은 층구분은 하나다."""

    __tablename__ = "wd_wps_layer"
    __table_args__ = (UniqueConstraint("wps_rev_seq", "layer_kind"),)
    layer_seq = pk(Int, auto=True)
    wps_rev_seq = req(Int)
    sort_no = req(Int)
    layer_kind = req(Code)  # 4505
    process = req(Code)  # 4501
    filler_form = opt(Code)  # 4511
    filler_class = opt(Str(30))
    f_no = opt(Str(5))
    filler_dia_text = req(Str(20))
    current_range = req(NStr(50))
    voltage_range = req(NStr(50))
    polarity = req(NStr(20))
    travel_range = opt(NStr(50))


class WdWpsChange(Base, AuditMixin):
    """WPS 변경 변수."""

    __tablename__ = "wd_wps_change"
    change_seq = pk(Int, auto=True)
    wps_rev_seq = req(Int)
    item = req(NStr(100))
    before_text = req(NStr(200))
    after_text = req(NStr(200))
    var_kind = req(Code)  # 4502
    pqr_seq = opt(Int)
    recorded_by = req(Int)
    recorded_at = req(DT)


# ---------------------------------------------------------------- 6.3 용접사·자격·연속성


class WdWelder(Base, AuditMixin):
    """용접사."""

    __tablename__ = "wd_welder"
    __change_log__ = True
    welder_seq = pk(Int, auto=True)
    worker_seq = req(Int, unique=True)  # 01 md_worker
    stamp_no = req(Str(10), unique=True)
    status = req(Code)  # 4517
    registered_at = req(D)
    stamp_assigned_by = req(Int)
    remark = opt(NStr(200))


class WdWpq(Base, AuditMixin):
    """용접사 자격 기록."""

    __tablename__ = "wd_wpq"
    wpq_seq = pk(Int, auto=True)
    wpq_no = req(Str(30), unique=True)
    welder_seq = req(Int)
    process = req(Code)  # 4501
    test_kind = req(Code)  # 4518
    test_date = req(D)
    test_wps_rev_seq = opt(Int)
    cp_p_no = req(Str(5))
    cp_thk_mm = req(D92)
    cp_od_mm = opt(D92)
    cp_position = req(Str(10))
    cp_f_no = req(Str(5))
    cp_backing = req(NStr(30))
    test_method = req(NStr(50))
    result = req(Code)  # ERP 6034
    witness = req(NStr(100))
    test_org = opt(NStr(100))
    rng_thk_max_mm = opt(D92)
    rng_od_min_mm = opt(D92)
    rng_positions = req(Str(50))
    rng_f_nos = req(Str(30))
    rng_backing = opt(NStr(30))
    rng_p_nos = opt(NStr(50))
    status = req(Code)  # 4519
    canceled_by = opt(Int)
    canceled_at = opt(DT)
    cancel_reason = opt(NStr(500))
    cancel_released_by = opt(Int)
    cancel_released_at = opt(DT)
    cancel_release_reason = opt(NStr(500))
    attach_group_seq = req(Int)
    sec_grade = req(Code)  # 기본 사내
    data_origin = req(Code)


class WdQualState(Base, AuditMixin):
    """프로세스별 자격 상태(용접사 × 프로세스)."""

    __tablename__ = "wd_qual_state"
    welder_seq = pk(Int)
    process = pk(Code)
    qual_state = req(Code)  # 4503
    last_used_date = opt(D)
    last_used_src = opt(Code)  # 4506
    expire_date = opt(D)
    gov_wpq_seq = opt(Int)
    retest_plan_date = opt(D)
    judged_at = req(DT)
    judged_job_run_seq = opt(BigId)  # WD.QUAL.DAILY 실행(01 sy_job_run)


class WdWelderLog(Base, AuditMixin):
    """연속성 기록(welder's log). 용접기록 출처는 (welder_seq, process, used_date)마다 한 줄이다(7.4절 처리가 지킨다)."""

    __tablename__ = "wd_welder_log"
    log_seq = pk(BigId, auto=True)
    welder_seq = req(Int)
    process = req(Code)
    used_date = req(D)
    src_kind = req(Code)  # 4506
    pass_count = req(Int, default=0)
    first_joint_no = opt(Str(20))
    last_joint_no = opt(Str(20))
    wo_nos = opt(Str(200))
    wpq_seq = opt(Int)
    place_text = opt(NStr(200))
    supervisor = opt(NStr(100))
    evidence_attach_group_seq = opt(Int)
    approval = req(Code)  # 4507
    entered_by = req(Int)
    entered_at = req(DT)
    approved_by = opt(Int)
    approved_at = opt(DT)
    reject_reason = opt(NStr(200))
    is_corrected = flag()
    correct_reason = opt(NStr(200))


class WdQualHist(Base, AuditMixin):
    """자격 이력."""

    __tablename__ = "wd_qual_hist"
    hist_seq = pk(BigId, auto=True)
    welder_seq = req(Int)
    process = req(Code)
    event = req(Code)  # 4516
    from_state = opt(Code)
    to_state = opt(Code)
    last_used_date = opt(D)
    expire_date = opt(D)
    reason = req(NStr(500))
    ref_table = opt(Str(30))
    ref_seq = opt(BigId)
    by_user = opt(Int)  # SYSTEM이면 배치
    job_run_seq = opt(BigId)
    at = req(DT)


# ---------------------------------------------------------------- 6.4 용접재료


class WdConsumable(Base, AuditMixin):
    """용접재료 기준."""

    __tablename__ = "wd_consumable"
    __change_log__ = True
    cons_seq = pk(Int, auto=True)
    item_seq = req(Int, unique=True)  # 01 md_item
    sfa_spec = req(Str(20))
    aws_class = req(Str(30))
    f_no = req(Str(5))
    a_no = opt(Str(5))
    form = req(Code)  # 4511
    dia_mm = req(D52)
    processes = req(Str(50))
    brand = opt(NStr(100))
    dry_required = flag()
    dry_temp_c = opt(Int)
    dry_hours = opt(D52)
    hold_oven_temp_c = opt(Int)
    quiver_temp_c = opt(Int)
    exposure_hours = opt(D52)
    redry_max = opt(Int)
    storage_note = opt(NStr(200))
    use_yn = flag(True)


class WdConsIssue(Base, AuditMixin):
    """용접재료 불출."""

    __tablename__ = "wd_cons_issue"
    issue_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    tag_seq = req(Int)  # 03 mt_idtag
    cons_seq = req(Int)
    welder_seq = req(Int)
    wo_seq = req(Int)
    crew_seq = req(Int)
    qty_issued = req(Qty)
    unit_cd = req(Str(10))
    issued_at = req(DT)
    issued_by = req(Int)
    container_no = opt(NStr(30))
    limit_at = opt(DT)
    limit_extended_by = opt(Int)
    limit_extend_reason = opt(NStr(200))
    qty_returned = req(Qty, default=0)
    qty_scrapped = req(Qty, default=0)
    returned_at = opt(DT)
    returned_by = opt(Int)
    scrap_reason = opt(NStr(200))
    redry_needed = flag()
    status = req(Code)  # 4512
    self_issue = flag()
    term_seq = opt(Int)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    remark = opt(NStr(200))


class WdConsDry(Base, AuditMixin):
    """용접재료 건조."""

    __tablename__ = "wd_cons_dry"
    dry_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    tag_seq = req(Int)  # 03 식별표
    cons_seq = req(Int)
    act_kind = req(Code)  # 4513
    oven_no = req(NStr(30))
    oven_gauge_no = opt(Str(20))  # 05 계측기 번호
    gauge_warn = flag()
    qty = req(Qty)
    temp_c = req(Int)
    start_at = req(DT)
    end_at = opt(DT)
    redry_count = req(Int, default=0)
    by_worker = req(Int)
    term_seq = opt(Int)
    remark = txt(200)


# ---------------------------------------------------------------- 6.5 이음유형·일람표·이음


class WdJointType(Base, AuditMixin):
    """이음유형."""

    __tablename__ = "wd_joint_type"
    __change_log__ = True
    jt_seq = pk(Int, auto=True)
    jt_abbr = req(Str(4), unique=True)
    jt_name = req(NStr(50))
    weld_form = req(NStr(20))
    sort_no = req(Int, default=0)
    use_yn = flag(True)
    remark = txt(200)


class WdJointTypeNde(Base, AuditMixin):
    """이음유형 기본 검사 요구."""

    __tablename__ = "wd_joint_type_nde"
    __change_log__ = True
    jt_seq = pk(Int)
    sort_no = pk(Int)
    insp_item_seq = req(Int)  # 01 md_insp_item
    extent_pct = req(D51)
    stage = req(Code)  # 4508


class WdWeldmap(Base, AuditMixin):
    """이음 일람표 머리."""

    __tablename__ = "wd_weldmap"
    map_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    wo_seq = req(Int, unique=True)  # 02 wo_workorder
    item_seq = req(Int)
    drawing_no = req(NStr(50))
    dwg_rev_no = req(Str(5))
    status = req(Code)  # 4520
    confirmed_by = opt(Int)
    confirmed_at = opt(DT)
    map_attach_group_seq = opt(Int)
    joint_cnt = req(Int, default=0)
    pjt_no = req(Str(20))
    unit_no = req(Str(30))
    wbs_key = opt(Char(36))
    sec_grade = req(Code)
    data_origin = req(Code)
    remark = opt(NStr(200))


class WdJoint(Base, AuditMixin):
    """이음."""

    __tablename__ = "wd_joint"
    __table_args__ = (
        Index("ix_wd_joint_wo_void_status", "wo_seq", "is_void", "status"),
        Index("ix_wd_joint_map", "map_seq"),
        Index("ix_wd_joint_base_a", "base_a_seq"),
        Index("ix_wd_joint_base_b", "base_b_seq"),
        Index("ix_wd_joint_pwht_charge", "pwht_charge_seq"),
    )
    joint_seq = pk(Int, auto=True)
    joint_no = req(Str(20), unique=True)
    plant_seq = req(Int)
    map_seq = req(Int)
    item_seq = req(Int)
    wo_seq = req(Int)
    jt_seq = req(Int)
    drawing_no = opt(NStr(50))
    sheet_no = opt(Str(10))
    location = req(NStr(50))
    weld_position = req(Str(5))
    od_mm = opt(D92)
    thk_mm = req(D92)
    base_a_kind = opt(Code)  # 03 3515
    base_b_kind = opt(Code)
    base_a_seq = opt(Int)
    base_b_seq = opt(Int)
    base_a_no = opt(Str(40))
    base_b_no = opt(Str(40))
    base_a_heat = opt(Str(40))
    base_b_heat = opt(Str(40))
    base_a_p_no = opt(Str(5))
    base_b_p_no = opt(Str(5))
    wps_rev_seq = req(Int)
    combo_seq = opt(Int)
    pwht_req = flag()
    pwht_charge_seq = opt(Int)  # ht_charge
    pwht_done_at = opt(DT)
    status = req(Code)  # 4504
    repair_rev = req(Int, default=0)
    repair_seq = opt(Int)
    fitup_at = opt(DT)
    welded_at = opt(DT)
    last_insp_no = opt(Str(20))
    is_void = flag()
    void_reason = opt(NStr(200))
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    wbs_key = opt(Char(36))
    sec_grade = req(Code)
    data_origin = req(Code)
    remark = opt(NStr(200))


class WdJointNde(Base, AuditMixin):
    """이음 검사 요구."""

    __tablename__ = "wd_joint_nde"
    nde_seq = pk(Int, auto=True)
    joint_seq = req(Int)
    repair_rev = req(Int, default=0)
    insp_item_seq = req(Int)  # 01 md_insp_item
    extent_pct = req(D51)
    stage = req(Code)  # 4508
    req_status = req(Code)  # 4509
    insp_seq = opt(Int)  # 05
    insp_no = opt(Str(20))
    judged_at = opt(DT)
    is_extra = flag()
    src_note = opt(NStr(100))


class WdJointHist(Base, AuditMixin):
    """이음 이력."""

    __tablename__ = "wd_joint_hist"
    hist_seq = pk(BigId, auto=True)
    joint_seq = req(Int)
    event = req(Code)  # 4521
    from_status = opt(Code)
    to_status = opt(Code)
    repair_rev = req(Int, default=0)
    ref_text = req(NStr(100), default="")
    result_seq = opt(Int)
    by_worker = opt(Int)
    by_user = opt(Int)
    src = req(Str(10))  # POP·관리화면·05·배치
    detail = req(NStr(500), default="")
    at = req(DT)


# ---------------------------------------------------------------- 6.6 용접 기록·보수


class WdFitup(Base, AuditMixin):
    """취부."""

    __tablename__ = "wd_fitup"
    fitup_seq = pk(Int, auto=True)
    joint_seq = req(Int)
    repair_rev = req(Int, default=0)
    result_seq = req(Int)  # 03 실적
    gap_mm = req(D52)
    hilo_mm = req(D52)
    bevel_deg = opt(D51)
    clean_ok = flag()
    purge_ok = opt(Bit)
    tack_pass_seq = opt(BigId)  # 가용접 패스
    judge = req(Code)  # ERP 6034
    is_refit = flag()
    measured_by = req(Int)
    at = req(DT)
    term_seq = req(Int)
    note = txt(200)


class WdWeld(Base, AuditMixin):
    """용접 기록(이음 x 차수). 고유 (joint_seq, repair_rev)는 상태가 취소가 아닌 것만이라 처리가 지킨다(머리말)."""

    __tablename__ = "wd_weld"
    __table_args__ = (Index("ix_wd_weld_joint_rev", "joint_seq", "repair_rev"),)
    weld_seq = pk(Int, auto=True)
    joint_seq = req(Int)
    repair_rev = req(Int, default=0)
    wo_seq = req(Int)
    repair_seq = opt(Int)
    status = req(Code)  # 4522
    started_at = req(DT)
    done_at = opt(DT)
    done_by = opt(Int)
    vt_judge = opt(Code)  # ERP 6034
    vt_checks = opt(Str(100))
    stamp_marked = flag()
    vt_note = opt(NStr(200))
    vt_attach_group_seq = opt(Int)
    first_result_seq = opt(Int)
    done_result_seq = opt(Int)


class WdWeldPass(Base, AuditMixin):
    """패스."""

    __tablename__ = "wd_weld_pass"
    __table_args__ = (
        Index("ix_wd_weld_pass_welder_start", "welder_seq", "start_at"),  # 연속성 계산
        Index("ix_wd_weld_pass_result", "result_seq"),  # linked_count
        Index("ix_wd_weld_pass_tag", "tag_seq"),  # 06 역추적
    )
    pass_seq = pk(BigId, auto=True)
    weld_seq = req(Int)
    pass_no = req(Int)  # 0(가용접)부터
    layer_kind = req(Code)  # 4505
    welder_seq = req(Int)
    process = req(Code)
    wps_rev_seq = req(Int)
    combo_seq = req(Int)
    layer_seq = req(Int)
    cons_issue_seq = opt(Int)
    tag_seq = opt(Int)
    filler_dia_mm = opt(D52)
    position = req(Str(5))
    preheat_c = opt(Int)
    interpass_c = opt(Int)
    amp = opt(D71)
    volt = opt(D71)
    result_seq = req(Int)
    start_at = req(DT)
    end_at = opt(DT)
    status = req(Code)  # 4523
    qual_state_at_save = req(Code)  # 4503
    qual_expire_at_save = opt(D)
    wpq_seq = req(Int)
    recorded_by = req(Int)
    term_seq = opt(Int)
    note = opt(NStr(200))


class WdWeldEdit(Base, AuditMixin):
    """용접 기록 정정 이력."""

    __tablename__ = "wd_weld_edit"
    edit_seq = pk(BigId, auto=True)
    table_name = req(Str(30))  # wd_fitup, wd_weld, wd_weld_pass
    row_seq = req(BigId)
    action = req(Str(4))  # 정정, 취소
    changes = req(NText)  # JSON: 항목, 이전, 이후
    reason = req(NStr(200))
    by_user = opt(Int)
    by_worker = opt(Int)
    at = req(DT)


class WdRepair(Base, AuditMixin):
    """보수 차수."""

    __tablename__ = "wd_repair"
    __table_args__ = (UniqueConstraint("joint_seq", "repair_rev"),)
    repair_seq = pk(Int, auto=True)
    joint_seq = req(Int)
    repair_rev = req(Int)  # 1, 2, ...
    ncr_seq = opt(Int)
    ncr_no = opt(Str(20))
    rework_wo_seq = req(Int)
    repair_wps_rev_seq = req(Int)
    repair_combo_seq = req(Int)
    status = req(Code)  # 4510
    opened_at = req(DT)
    over_limit = flag()
    over_approval = opt(Code)  # 4507
    over_approved_by = opt(Int)
    over_approved_at = opt(DT)
    over_reason = opt(NStr(500))
    exc_method = opt(NStr(30))
    exc_depth_mm = opt(D52)
    exc_check_item_seq = opt(Int)  # 01 md_insp_item
    exc_judge = opt(Code)  # ERP 6034
    exc_by = opt(Int)
    exc_checked_by = opt(Int)
    exc_at = opt(DT)
    exc_result_seq = opt(Int)
    exc_attach_group_seq = opt(Int)
    weld_seq = opt(Int)
    pwht_reset = flag()
    closed_at = opt(DT)
    cancel_reason = opt(NStr(200))
