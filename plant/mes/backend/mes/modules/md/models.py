"""기준정보(md) 테이블 — MES 01 6.6절(ERP 수신본 17) + 6.7절(MES 고유 11) = 28개.

- 수신본은 `ReceivedMixin`이 `erp_changed_at`·`if_request_id`·`erp_deleted`를 준다(6.0절). ERP의 `*_seq`는 받지 않고
  코드로 이어 MES의 `*_seq`를 따로 매긴다(개요 5.2절). 표의 "MES 칸"은 수신이 덮어쓰지 않는 칸이다.
- 코드값 칸의 `# nnnn`은 사용자정의코드 대분류(01 3.2절). 외래 키는 걸지 않는다(sy/models.py 머리말).
"""

from __future__ import annotations

from sqlalchemy import UniqueConstraint

from plant_common.db import AuditMixin
from plant_common.db.types import Char, Code, D, DT, Int, NStr, Qty, SmallInt, Str, TimeOfDay

from ...db import Base
from ..cols import ReceivedMixin, flag, opt, pk, req

# ---------------------------------------------------------------- 6.6 기준정보 수신본 (IF-MES-01)


class MdPlant(Base, AuditMixin, ReceivedMixin):
    """공장. ERP 사업단위가 원천이다."""

    __tablename__ = "md_plant"
    plant_seq = pk(Int, auto=True)
    biz_unit_cd = req(Str(10), unique=True)  # ERP 키
    plant_name = req(NStr(50))
    use_yn = flag(True)
    plant_abbr = req(Str(5))  # MES 칸. 처음 받을 때 사업단위코드의 앞 5자
    pop_use_yn = flag()  # MES 칸. 처음 받을 때 0
    remark = opt(NStr(200))  # MES 칸


class MdDept(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_dept"
    dept_seq = pk(Int, auto=True)
    dept_cd = req(Str(10), unique=True)
    dept_name = req(NStr(50))
    up_dept_cd = opt(Str(10))
    biz_unit_cd = req(Str(10))
    use_yn = flag(True)


class MdWorker(Base, AuditMixin, ReceivedMixin):
    """작업자(사원 수신본). 04·05가 자격을 붙인다."""

    __tablename__ = "md_worker"
    worker_seq = pk(Int, auto=True)
    emp_no = req(Str(20), unique=True)  # 사원번호 또는 외부직원번호(X 머리). ERP 키
    worker_name = req(NStr(50))
    plant_seq = opt(Int)
    dept_cd = req(Str(10))
    work_dept_cd = req(Str(10))
    job = opt(Code)  # ERP 2006
    employ_type = req(Code)  # ERP 2002
    emp_kind = req(Code)  # ERP 2001
    cust_seq = opt(Int)  # md_cust. 외부직원
    work_status = req(Code)  # ERP 2003
    contract_from = opt(D)
    contract_to = opt(D)
    email = opt(Str(100))
    pop_yn = flag()  # MES 칸
    remark = opt(NStr(200))  # MES 칸


class MdCust(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_cust"
    cust_seq = pk(Int, auto=True)
    cust_cd = req(Str(20), unique=True)
    cust_name = req(NStr(100))
    biz_reg_no = req(Str(10))
    cust_class = opt(Code)  # ERP 1102
    cust_kinds = req(Str(50))  # ERP 1101 코드를 쉼표로
    trade_status = req(Code)  # ERP 1104


class MdItem(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_item"
    item_seq = pk(Int, auto=True)
    item_no = req(NStr(50), unique=True)  # 품번. ERP 키
    item_name = req(NStr(200))
    spec = req(NStr(200))
    asset_name = req(NStr(30))  # 품목자산분류. ERP는 이름으로 보낸다
    item_class_name = opt(NStr(50))  # 품목소분류
    base_unit_cd = req(Str(10))
    base_unit_name = req(NStr(20))
    proc_type = req(Code)  # ERP 1107
    is_lot = flag()
    material = req(NStr(100))
    drawing_no = opt(NStr(50))
    drawing_url = opt(NStr(500))
    item_status = req(Code)  # ERP 1105
    erp_pjt_no = opt(Str(20))
    pjt_item_kind = opt(Code)  # ERP 1114
    unit_order = opt(SmallInt)
    sec_grade = req(Code)  # 1511. ERP 값을 그대로 받는다
    data_origin = req(Code)  # 1512
    item_abbr = req(Str(10))  # MES 칸. 04 이음번호의 (P)


class MdWh(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_wh"
    wh_seq = pk(Int, auto=True)
    wh_cd = req(Str(10), unique=True)
    wh_name = req(NStr(50))
    plant_seq = req(Int)
    wh_type = req(Code)  # ERP 1111
    os_cust_seq = opt(Int)
    use_yn = flag(True)


class MdProc(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_proc"
    proc_seq = pk(Int, auto=True)
    proc_cd = req(Str(10), unique=True)  # P10~P90
    proc_name = req(NStr(100))
    proc_abbr = req(NStr(20))
    is_proc_insp = flag()
    is_last_default = flag()
    sort_no = req(Int, default=0)
    remark = req(NStr(1000), default="")  # 공정설명
    use_yn = flag(True)


class MdRouting(Base, AuditMixin, ReceivedMixin):
    """공정흐름유형(차수)."""

    __tablename__ = "md_routing"
    __table_args__ = (UniqueConstraint("routing_cd", "routing_rev"),)
    routing_seq = pk(Int, auto=True)
    routing_cd = req(Str(10))
    routing_name = req(NStr(100))
    routing_rev = req(Char(2))
    rev_name = req(NStr(100))
    use_yn = flag(True)


class MdRoutingStep(Base, AuditMixin, ReceivedMixin):
    """공정 순서. 유형·차수 하나의 순서는 수신 때 통째로 바뀐다(7.8절)."""

    __tablename__ = "md_routing_step"
    routing_seq = pk(Int)
    step_no = pk(Int)  # 순서 10·20…
    proc_seq = req(Int)
    is_last = flag()
    remark = opt(NStr(200))


class MdItemRouting(Base, AuditMixin, ReceivedMixin):
    """품목별공정흐름유형."""

    __tablename__ = "md_item_routing"
    __table_args__ = (UniqueConstraint("item_seq", "routing_seq"),)
    item_routing_seq = pk(Int, auto=True)
    item_seq = req(Int)
    routing_seq = req(Int)
    is_default = flag()  # 품목당 하나


class MdWorkcenter(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_workcenter"
    wc_seq = pk(Int, auto=True)
    wc_cd = req(Str(10), unique=True)  # ERP 키
    wc_name = req(NStr(100))
    wc_kind = req(Code)  # ERP 6010
    plant_seq = req(Int)
    prod_dept_cd = req(Str(10))
    os_cust_seq = opt(Int)
    field_wh_seq = opt(Int)
    day_capa_min = req(Int, default=0)  # 참고값
    use_yn = flag(True)


class MdItemProcWc(Base, AuditMixin, ReceivedMixin):
    """제품별공정별워크센터."""

    __tablename__ = "md_item_proc_wc"
    __table_args__ = (UniqueConstraint("item_seq", "routing_seq", "step_no", "wc_seq"),)
    item_proc_wc_seq = pk(Int, auto=True)
    item_seq = req(Int)
    routing_seq = req(Int)
    step_no = req(Int)
    wc_seq = req(Int)
    is_default = flag()  # 공정마다 하나
    proc_item_name = req(NStr(100))
    proc_item_no = req(Str(50))
    std_time_min = req(Int, default=0)


class MdBom(Base, AuditMixin, ReceivedMixin):
    """표준 BOM. 표준품만 온다."""

    __tablename__ = "md_bom"
    __table_args__ = (UniqueConstraint("parent_item_seq", "bom_rev", "serl"),)
    bom_seq = pk(Int, auto=True)
    parent_item_seq = req(Int)
    bom_rev = req(Char(2))
    serl = req(Int)
    child_item_seq = req(Int)
    unit_cd = req(Str(10))
    qty_numer = req(Qty)
    qty_denom = req(Qty)
    valid_from = req(D)
    valid_to = req(D)
    remark = opt(NStr(200))


class MdInspItem(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_insp_item"
    insp_item_seq = pk(Int, auto=True)
    insp_item_cd = req(Str(10), unique=True)  # ERP 키
    insp_item_name = req(NStr(100))
    is_incoming = flag()
    is_process = flag()
    is_final = flag()
    method = req(NStr(50))  # VT, PT, MT, RT, UT, 치수 등
    judge_kind = req(Char(1))  # P 합부 · N 수치
    std_value = req(NStr(50), default="")
    lower_limit = opt(Qty)
    upper_limit = opt(Qty)
    unit_name = req(NStr(20), default="")
    use_yn = flag(True)


class MdProcInspItem(Base, AuditMixin, ReceivedMixin):
    """공정별검사항목. 같은 공정·검사항목에 검사주체가 둘 이상일 수 있다(키에 `insp_party`)."""

    __tablename__ = "md_proc_insp_item"
    proc_seq = pk(Int)
    insp_item_seq = pk(Int)
    insp_party = pk(Code)  # ERP 6032
    sort_no = req(Int, default=0)
    witness_kind = opt(Code)  # ERP 6033
    is_required = flag()
    remark = opt(NStr(200))


class MdDefectType(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_defect_type"
    defect_type_seq = pk(Int, auto=True)
    defect_type_cd = req(Str(10), unique=True)
    defect_type_name = req(NStr(100))
    insp_item_seq = opt(Int)  # 관련 검사항목
    use_yn = flag(True)


class MdDefectCause(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "md_defect_cause"
    defect_cause_seq = pk(Int, auto=True)
    defect_cause_cd = req(Str(10), unique=True)
    defect_cause_name = req(NStr(100))
    use_yn = flag(True)


# ---------------------------------------------------------------- 6.7 MES 고유 기준정보


class MdCrew(Base, AuditMixin):
    """작업반. 02 배분, 03 실적이 `crew_seq`를 가리킨다."""

    __tablename__ = "md_crew"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("plant_seq", "crew_cd"),)
    crew_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    wc_seq = req(Int)  # 저장 뒤 바꿀 수 없다
    crew_cd = req(Str(20))  # WC150-A
    crew_name = req(NStr(50))
    leader_worker_seq = opt(Int)
    input_kind = req(Code)  # 1533
    output_kind = req(Code)  # 1534
    sort_order = req(Int, default=0)
    use_yn = flag(True)
    remark = opt(NStr(200))


class MdCrewMember(Base, AuditMixin):
    """작업반 명단."""

    __tablename__ = "md_crew_member"
    __change_log__ = True
    crew_seq = pk(Int)
    worker_seq = pk(Int)
    from_date = pk(D)
    to_date = opt(D)
    is_primary = flag()  # 주 작업반. 같은 날 작업자마다 하나
    remark = opt(NStr(200))


class MdShift(Base, AuditMixin):
    """조업구분."""

    __tablename__ = "md_shift"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("plant_seq", "shift_kind", "valid_from"),)
    shift_seq = pk(Int, auto=True)
    plant_seq = req(Int)
    shift_kind = req(Code)  # 1506
    start_time = req(TimeOfDay)
    end_time = req(TimeOfDay)
    break1_from = opt(TimeOfDay)
    break1_to = opt(TimeOfDay)
    break2_from = opt(TimeOfDay)
    break2_to = opt(TimeOfDay)
    crosses_midnight = flag()  # 종료 <= 시작이면 1(자동)
    valid_from = req(D)
    use_yn = flag(True)


class MdCrewShift(Base, AuditMixin):
    """작업반 조업 패턴. 같은 작업반의 기간은 겹치지 않는다."""

    __tablename__ = "md_crew_shift"
    __change_log__ = True
    crew_shift_seq = pk(Int, auto=True)
    crew_seq = req(Int)
    from_date = req(D)
    to_date = opt(D)
    pattern = req(Code)  # 1507
    reason = req(NStr(200))
    ref_text = opt(NStr(50))  # 근거 예 CU-001


class MdPlantCalendar(Base, AuditMixin):
    """공장 달력."""

    __tablename__ = "md_plant_calendar"
    __change_log__ = True
    plant_seq = pk(Int)
    cal_date = pk(D)
    cal_kind = req(Code)  # 1508
    target_shift = opt(Code)  # 1506. NULL = 모두
    remark = opt(NStr(200))


class MdStdDoc(Base, AuditMixin):
    """표준류(작업표준서·검사기준서)."""

    __tablename__ = "md_std_doc"
    __change_log__ = True
    doc_seq = pk(Int, auto=True)
    doc_kind = req(Code)  # 1509
    doc_no = req(Str(20), unique=True)  # WI-P50-003, IS-P70-001
    title = req(NStr(200))
    main_proc_seq = req(Int)  # 채번 (P)
    owner_dept_cd = opt(Str(10))
    ref_doc_text = opt(NStr(200))  # 예 WPS-GT-012 Rev.2
    current_rev_seq = opt(Int)  # 유효 개정. 없으면 NULL
    use_yn = flag(True)  # 폐지하면 0
    remark = opt(NStr(200))


class MdStdDocRev(Base, AuditMixin):
    """표준류 개정. 06 데이터북이 `doc_rev_seq`를 가리킬 수 있다."""

    __tablename__ = "md_std_doc_rev"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("doc_seq", "rev_no"),)
    doc_rev_seq = pk(Int, auto=True)
    doc_seq = req(Int)
    rev_no = req(Str(5))  # 0부터 하나씩
    status = req(Code)  # 1510
    change_summary = req(NStr(1000), default="")
    effective_from = req(D)
    sec_grade = req(Code)
    data_origin = req(Code)
    attach_group_seq = req(Int)  # 본문 파일
    extract_attach_group_seq = opt(Int)  # 발췌본 파일(작업표준서만)
    extract_grade = opt(Code)
    drafted_by = req(Int)
    reviewed_by = opt(Int)
    reviewed_at = opt(DT)
    approved_by = opt(Int)  # 작성자와 달라야 한다
    approved_at = opt(DT)
    obsoleted_at = opt(DT)


class MdStdDocScope(Base, AuditMixin):
    """표준류 적용 범위. NULL은 "모두"다(7.10절)."""

    __tablename__ = "md_std_doc_scope"
    scope_seq = pk(Int, auto=True)
    doc_seq = req(Int)
    proc_seq = req(Int)
    item_seq = opt(Int)
    routing_seq = opt(Int)
    wc_seq = opt(Int)
    remark = opt(NStr(200))


class MdDrawing(Base, AuditMixin):
    __tablename__ = "md_drawing"
    __change_log__ = True
    dwg_seq = pk(Int, auto=True)
    drawing_no = req(NStr(50), unique=True)
    title = req(NStr(200))
    erp_pjt_no = opt(Str(20))
    current_rev_seq = opt(Int)  # 유효 Rev
    use_yn = flag(True)
    remark = opt(NStr(200))


class MdDrawingRev(Base, AuditMixin):
    """도면 개정(검토 단계 없음). 06 데이터북이 `dwg_rev_seq`를 가리킬 수 있다."""

    __tablename__ = "md_drawing_rev"
    __change_log__ = True
    __table_args__ = (UniqueConstraint("dwg_seq", "rev_no"),)
    dwg_rev_seq = pk(Int, auto=True)
    dwg_seq = req(Int)
    rev_no = req(Str(5))  # 설계가 정한 값
    status = req(Code)  # 1510
    change_summary = req(NStr(1000), default="")
    effective_from = req(D)
    sec_grade = req(Code)  # 연결 품목 등급 이상
    data_origin = req(Code)
    sheet_count = req(Int, default=1)
    attach_group_seq = req(Int)  # 도면 파일
    registered_by = req(Int)
    approved_by = opt(Int)
    approved_at = opt(DT)
    obsoleted_at = opt(DT)


class MdDrawingItem(Base, AuditMixin):
    """도면 <-> 품목. 같은 도면을 쓰는 여러 호기의 품목을 건다."""

    __tablename__ = "md_drawing_item"
    dwg_seq = pk(Int)
    item_seq = pk(Int)
