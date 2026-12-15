"""검사(qi) 테이블 — MES 05 6.2~6.5절. 21개 + AI 09 5.1절의 `qi_nde_ai`.

- 공통 컬럼 `created_by/at`, `updated_by/at`은 `AuditMixin`이 준다(6.0절).
- 다른 테이블을 가리키는 `*_seq`는 정수 칸으로만 두고 외래 키를 걸지 않는다(01 모델과 같다).
- NULL 여부는 설계서 표대로다. 표에 "NULL"이 없는 칸은 NOT NULL이다.
- 6.0절 "@audited" 대상(`qi_itp_tpl`, `qi_itp_tpl_act`, `qi_witness`, `qi_inspector_cert`)은 `__change_log__ = True`.
- `pjt_no`, `unit_no`, `wbs_key`는 설계서가 형식만 적고 NULL을 적은 칸이라 모두 NULL 허용으로 뒀다.
"""

from __future__ import annotations

from sqlalchemy import Index, Numeric, UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import BigId, Bit, Char, Code, D, DT, Int, NStr, NText, Qty, Str

from ...db import Base
from ..cols import flag, opt, pk, req

D93 = Numeric(9, 3)  # 압력(MPa)
D53 = Numeric(5, 3)
D92 = Numeric(9, 2)  # 길이·크기(mm)
D51 = Numeric(5, 1)


# ---------------------------------------------------------------- 6.2 ITP


class QiItpTpl(Base, AuditMixin):
    """ITP 템플릿."""

    __tablename__ = "qi_itp_tpl"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("tpl_cd", "rev_no"),)
    tpl_seq = pk(Int, auto=True)
    tpl_cd = req(Str(20))
    tpl_name = req(NStr(100))
    rev_no = req(Int)
    routing_cds = req(Str(100))
    code_basis = opt(NStr(200))
    rev_status = req(Code)  # 1510
    change_note = opt(NStr(500))
    approved_by = opt(Int)
    approved_at = opt(DT)
    remark = opt(NStr(200))


class QiItpTplAct(Base, AuditMixin):
    """템플릿 활동."""

    __tablename__ = "qi_itp_tpl_act"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("tpl_seq", "sort_no"),)
    tpl_act_seq = pk(Int, auto=True)
    tpl_seq = req(Int)
    sort_no = req(Int)
    act_name = req(NStr(100))
    act_kind = req(Code)  # 5503
    proc_cd = opt(Str(10))
    insp_item_seq = opt(Int)
    std_ref = opt(NStr(200))
    accept_text = opt(NStr(500))
    hydro_factor = opt(D53)
    hold_min = opt(Int)
    record_form = opt(NStr(100))
    block_target = req(Code)  # 5504
    pt_self = opt(Code)  # 5502
    pt_ai = opt(Code)
    pt_owner = opt(Code)
    remark = opt(NStr(200))


class QiItp(Base, AuditMixin):
    """생산계획 ITP."""

    __tablename__ = "qi_itp"
    itp_seq = pk(Int, auto=True)
    itp_no = req(Str(30), unique=True)
    plan_seq = req(Int, unique=True)
    plant_seq = req(Int)
    tpl_seq = req(Int)
    rev_no = req(Int)
    status = req(Code)  # 5501
    item_seq = req(Int)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    wbs_key = opt(Char(36))
    int_approved_by = opt(Int)
    int_approved_at = opt(DT)
    ai_review_by = opt(Int)
    ai_review_at = opt(D)
    ai_review_note = opt(NStr(500))
    ai_attach_group_seq = opt(Int)
    owner_approved_by = opt(Int)
    owner_approved_at = opt(D)
    owner_attach_group_seq = opt(Int)
    sec_grade = req(Code)  # 1511
    data_origin = req(Code)  # 1512
    remark = opt(NStr(200))


class QiItpAct(Base, AuditMixin):
    """ITP 활동."""

    __tablename__ = "qi_itp_act"
    __table_args__ = (UniqueConstraint("itp_seq", "sort_no"),)
    act_seq = pk(Int, auto=True)
    itp_seq = req(Int)
    sort_no = req(Int)
    act_name = req(NStr(100))
    act_kind = req(Code)  # 5503
    proc_seq = opt(Int)
    step_no = opt(Int)
    insp_item_seq = opt(Int)
    std_ref = opt(NStr(200))
    accept_text = opt(NStr(500))
    hydro_factor = opt(D53)
    hold_min = opt(Int)
    record_form = opt(NStr(100))
    block_target = req(Code)  # 5504
    pt_self = opt(Code)  # 5502
    pt_ai = opt(Code)
    pt_owner = opt(Code)
    std_doc_rev_seq = opt(Int)
    from_tpl_act_seq = opt(Int)
    added_rev = req(Int)
    is_void = flag()
    remark = opt(NStr(200))


class QiItpPointRun(Base, AuditMixin):
    """포인트 실행. 활동 x 주체 x 작업지시마다 한 줄."""

    __tablename__ = "qi_itp_point_run"
    # wo_seq는 NULL 가능(공정에 매지 않은 활동). 고유는 설계서 그대로 세 칸.
    __table_args__ = (UniqueConstraint("act_seq", "insp_party", "wo_seq"),)
    run_seq = pk(Int, auto=True)
    act_seq = req(Int)
    insp_party = req(Code)  # ERP 6032
    point_kind = req(Code)  # 5502
    wo_seq = opt(Int)
    block_wo_seq = opt(Int)
    status = req(Code)  # 5505
    req_seq = opt(Int)
    notice_seq = opt(Int)
    insp_seq = opt(Int)
    done_at = opt(DT)
    waive_reason = opt(NStr(200))
    waive_attach_group_seq = opt(Int)
    waived_by = opt(Int)
    cond_note = opt(NStr(500))  # 부적합 조건부동의의 조건(예 "보수 뒤 RT 영상 공인검사원 R") — 재작업지시의 보수 활동 공인검사원 행에 덧붙인다(05 7.12절)


class QiItpRev(Base, AuditMixin):
    """ITP 개정 이력."""

    __tablename__ = "qi_itp_rev"
    itp_seq = pk(Int)
    rev_no = pk(Int)
    reason = req(NStr(500))
    changes = req(NText)  # JSON: 활동, 칸, 이전, 이후
    int_approved_by = opt(Int)
    ai_review_by = opt(Int)
    owner_approved_by = opt(Int)
    confirmed_at = opt(DT)
    attach_group_seq = opt(Int)


# ---------------------------------------------------------------- 6.3 공정 이동표


class QiTrv(Base, AuditMixin):
    """공정 이동표. ITP와 1:1."""

    __tablename__ = "qi_trv"
    itp_seq = pk(Int)
    trv_status = req(Str(6))  # 진행·확인완료
    confirmed_by = opt(Int)
    confirmed_at = opt(DT)
    print_attach_group_seq = opt(Int)
    print_rev = opt(Int)


class QiTrvSign(Base, AuditMixin):
    """이동표 서명."""

    __tablename__ = "qi_trv_sign"
    sign_seq = pk(Int, auto=True)
    itp_seq = req(Int)
    act_seq = req(Int)
    wo_seq = opt(Int)
    sign_col = req(Code)  # 5531
    signer_worker_seq = opt(Int)
    witness_seq = opt(Int)
    sign_date = req(D)
    proxy_by = opt(Int)
    attach_group_seq = opt(Int)
    sign_method = req(Str(4))  # 전자·대리·직접
    is_void = flag()


# ---------------------------------------------------------------- 6.4 검사 요청과 입회


class QiReq(Base, AuditMixin):
    """검사 요청."""

    __tablename__ = "qi_req"
    req_seq = pk(Int, auto=True)
    req_no = req(Str(20), unique=True)
    plant_seq = req(Int)
    wo_seq = req(Int)
    act_seq = req(Int)
    target_kind = req(Str(6))  # 작업지시·이음·품목
    want_at = req(DT)
    status = req(Code)  # 5506
    requested_by = req(Int)
    requested_at = req(DT)
    term_seq = opt(Int)
    call_seq = opt(Int)
    accepted_by = opt(Int)
    accepted_at = opt(DT)
    reject_reason = opt(NStr(200))
    note = opt(NStr(500))
    attach_group_seq = opt(Int)


class QiReqTarget(Base, AuditMixin):
    """요청 대상 이음."""

    __tablename__ = "qi_req_target"
    req_seq = pk(Int)
    joint_seq = pk(Int)
    joint_no = req(Str(30))
    repair_rev = req(Int)
    stage = req(Code)  # 04 4508


class QiNotice(Base, AuditMixin):
    """입회 통지."""

    __tablename__ = "qi_notice"
    notice_seq = pk(Int, auto=True)
    req_seq = req(Int)
    run_seq = req(Int)
    insp_party = req(Code)  # ERP 6032
    point_kind = req(Code)  # 5502
    witness_seq = opt(Int)
    due_at = req(DT)
    notice_at = opt(DT)
    method = opt(Code)  # 5507
    notice_text = opt(NText)
    appoint_at = opt(DT)
    outcome = req(Code)  # 5508
    outcome_at = opt(DT)
    outcome_reason = opt(NStr(200))
    recorded_by = req(Int)
    attach_group_seq = opt(Int)


class QiWitness(Base, AuditMixin):
    """외부 입회자."""

    __tablename__ = "qi_witness"
    __change_log__ = True
    witness_seq = pk(Int, auto=True)
    witness_name = req(NStr(50))
    cust_seq = req(Int)
    insp_party = req(Code)  # ERP 6032 공인검사원·발주처
    cert_text = opt(NStr(100))
    phone = opt(Str(30))
    email = opt(Str(100))
    sign_attach_group_seq = opt(Int)
    pjt_no = opt(Str(20))  # NULL = 모두
    use_yn = flag(True)


# ---------------------------------------------------------------- 6.5 검사 기록


class QiInsp(Base, AuditMixin):
    """검사 기록."""

    __tablename__ = "qi_insp"
    __table_args__ = (
        Index("ix_qi_insp_wo_status", "wo_seq", "status"),
        Index("ix_qi_insp_act", "act_seq"),
        Index("ix_qi_insp_link", "link_insp_seq"),
        Index("ix_qi_insp_date", "insp_date"),
    )
    insp_seq = pk(Int, auto=True)
    insp_no = req(Str(20), unique=True)
    plant_seq = req(Int)
    insp_date = req(D)
    insp_form = req(Code)  # 5512
    mode = req(Code)  # 5511
    stage = req(Code)  # 5510
    wo_seq = req(Int)
    plan_seq = req(Int)
    proc_seq = req(Int)
    act_seq = opt(Int)
    run_seq = opt(Int)
    req_seq = opt(Int)
    insp_party = req(Code)  # ERP 6032
    witness_kind = opt(Code)  # ERP 6033
    inspector_seq = opt(Int)
    witness_seq = opt(Int)
    proxy_by = opt(Int)
    witness_way = opt(Code)  # 5508
    link_insp_seq = opt(Int)
    result_seq = opt(Int)
    report_no = req(Str(40))
    repair_rev = req(Int, default=0)
    judge = opt(Code)  # ERP 6034
    status = req(Code)  # 5509
    confirmed_by = opt(Int)
    confirmed_at = opt(DT)
    correct_cnt = req(Int, default=0)
    last_seq_no = opt(Int)
    ncr_seq = opt(Int)
    pjt_no = opt(Str(20))
    unit_no = opt(Str(30))
    wbs_key = opt(Char(36))
    sec_grade = req(Code)
    data_origin = req(Code)
    attach_group_seq = opt(Int)
    remark = opt(NStr(500))


class QiInspItem(Base, AuditMixin):
    """검사항목 결과."""

    __tablename__ = "qi_insp_item"
    insp_seq = pk(Int)
    insp_item_seq = pk(Int)
    sort_no = req(Int)
    result_value = opt(NStr(50))
    item_judge = req(Code)  # ERP 6034
    joint_pass = opt(Int)
    joint_fail = opt(Int)
    joint_exempt = opt(Int)
    note = opt(NStr(200))


class QiInspGauge(Base, AuditMixin):
    """검사에 쓴 계측기."""

    __tablename__ = "qi_insp_gauge"
    insp_seq = pk(Int)
    gauge_seq = pk(Int)
    gauge_no = req(Str(30))
    valid_at_use = flag()
    due_date_at_use = opt(D)
    use_role = req(NStr(30))


class QiNde(Base, AuditMixin):
    """비파괴검사 머리. 검사형태 비파괴검사와 1:1."""

    __tablename__ = "qi_nde"
    insp_seq = pk(Int)
    insp_item_seq = req(Int)
    std_doc_rev_seq = opt(Int)
    std_text = opt(NStr(100))
    technique = opt(NStr(100))
    media_kind = req(Code)  # 5513
    extent_pct = req(D51)
    shoot_cust_seq = opt(Int)
    shoot_from = opt(DT)
    shoot_to = opt(DT)
    shoot_result_seq = opt(Int)
    reader_seq = opt(Int)
    reader_cert_seq = opt(Int)
    reader_level = opt(Code)  # 5523


class QiNdeJoint(Base, AuditMixin):
    """이음별 비파괴검사 결과."""

    __tablename__ = "qi_nde_joint"
    insp_seq = pk(Int)
    joint_seq = pk(Int)
    repair_rev = pk(Int)
    joint_no = req(Str(30))
    stage = req(Code)  # 04 4508
    media_no = opt(Str(50))
    media_cnt = opt(Int)
    shot_at = opt(DT)
    shot_by = opt(Int)
    judge = req(Code)  # 5514
    defect_type_seq = opt(Int)
    ind_location = opt(NStr(100))
    ind_size_mm = opt(D92)
    ind_cnt = opt(Int)
    read_by = opt(Int)
    read_at = opt(DT)
    read_result_seq = opt(Int)
    attach_group_seq = opt(Int)
    j04_result = opt(Str(20))
    note = opt(NStr(200))


class QiNdeAi(Base, AuditMixin):
    """RT 영상마다 한 줄인 AI 선판독 참고 기록(AI 09 5.1절). 검사 기록이 아니다 — `qi_nde_joint`의 칸은 바꾸지 않고, IF-MES-07·데이터북·성적서로 나가지 않는다.

    연동의 `attach_seq`는 이 표의 `ai_seq`다(MES 첨부는 (묶음, 순번) 두 칸 키라 정수 하나가 없다). `file_hash`는 요청을 보낼 때의 영상 SHA-256 —
    IF-AI-28이 내줄 때 저장소에서 읽은 바이트와 다시 대조한다.
    """

    __tablename__ = "qi_nde_ai"
    __table_args__ = (UniqueConstraint("attach_group_seq", "serl"), Index("ix_qi_nde_ai_joint", "insp_seq", "joint_seq", "repair_rev"),
                      Index("ix_qi_nde_ai_request", "request_id"))
    ai_seq = pk(Int, auto=True)
    attach_group_seq = req(Int)
    serl = req(Int)
    file_hash = req(Char(64))
    insp_seq = req(Int)
    joint_seq = req(Int)
    repair_rev = req(Int)
    request_id = req(Str(40))
    status = req(Code)  # 5532
    reason = opt(Str(20))  # 띠없음·등급·해시불일치·서버오류·모델불일치
    film_score = opt(Numeric(5, 4))
    marks = opt(NText)  # 흔적 목록 JSON [{x,y,w,h,score,kind,kind_cd}], 50개까지. 좌표는 원본 영상 화소
    model_cd = opt(Str(40))
    threshold_cd = opt(Str(40))
    read_at = opt(DT)
    reader_viewed = flag()  # 검사원이 판독 화면(P05-05)에서 이 영상을 열었는가
    sample_pick = flag()  # 무작위 확인("자세히 판독")에 뽑혔는가 — 화면에 미리 알리지 않는다
    zoom_viewed = flag()  # 확대 보기를 한 번 이상 열었는가
    mismatch = opt(Code)  # 5533 놓침·흔적합격


class QiHydro(Base, AuditMixin):
    """수압시험. 검사형태 수압시험, 자체 기록과 1:1."""

    __tablename__ = "qi_hydro"
    insp_seq = pk(Int)
    target_item_seq = req(Int)
    prod_lot_no = opt(Str(30))
    mawp_mpa = req(D93)
    factor = req(D53)
    test_mpa = req(D93)
    test_mpa_reason = opt(NStr(200))
    medium = req(NStr(20))
    water_temp_c = opt(Int)
    hold_from = opt(DT)
    hold_to = opt(DT)
    hold_min = opt(Int)
    drop_mpa = opt(D93)
    visual_ok = opt(Bit)
    leak_yn = opt(Bit)
    leak_location = opt(NStr(200))
    gauge_ratio_pct = opt(D51)


class QiHydroStep(Base, AuditMixin):
    """승압 단계."""

    __tablename__ = "qi_hydro_step"
    insp_seq = pk(Int)
    step_no = pk(Int)
    at = req(DT)
    pressure_mpa = req(D93)
    gauge1_mpa = opt(D93)
    gauge2_mpa = opt(D93)
    note = req(NStr(100))


class QiInspLog(Base, AuditMixin):
    """검사 이력. 응용 계정은 넣기·읽기만(01 7.15절)."""

    __tablename__ = "qi_insp_log"
    log_seq = pk(BigId, auto=True)
    insp_seq = req(Int)
    event = req(Code)  # 5522
    changes = opt(NText)  # JSON: 칸, 이전, 이후
    reason = opt(NStr(200))
    seq_no = opt(Int)
    by_user = opt(Int)
    by_worker = opt(Int)
    term_seq = opt(Int)
    at = req(DT)


class QiInspectorCert(Base, AuditMixin):
    """검사원 자격."""

    __tablename__ = "qi_inspector_cert"
    __change_log__ = True
    cert_seq = pk(Int, auto=True)
    worker_seq = req(Int)
    insp_item_seq = req(Int)
    level = req(Code)  # 5523
    cert_no = req(Str(40))
    cert_basis = opt(NStr(100))
    issuer = opt(NStr(100))
    valid_from = req(D)
    valid_to = req(D)
    eye_exam_date = req(D)
    eye_next_date = req(D)
    state = req(Code)  # 5524
    stop_reason = opt(NStr(200))
    attach_group_seq = req(Int)
