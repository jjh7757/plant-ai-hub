"""조직 수신본(og) 테이블 — 그룹웨어 01 6.4절. 3개(IF-GW-01).

수신본은 `ReceivedMixin`이 `erp_changed_at`·`if_request_id`·`erp_deleted`를 준다(6.0절). ERP의 `*_seq`는 받지 않고
코드로 이어 그룹웨어의 `*_seq`를 따로 매긴다(개요 5.2절). 표에서 "그룹웨어 칸"은 수신이 덮어쓰지 않는 칸이다.
"""

from __future__ import annotations

from plant_common.db import AuditMixin
from plant_common.db.types import Code, D, DT, Int, NStr, SmallInt, Str

from ...db import Base
from ..cols import ReceivedMixin, flag, opt, pk, req


class OgBizUnit(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "og_biz_unit"
    biz_unit_seq = pk(Int, auto=True)
    biz_unit_cd = req(Str(10), unique=True)  # 사업단위코드
    biz_unit_name = req(NStr(50))
    use_yn = flag(True)


class OgDept(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "og_dept"
    dept_seq = pk(Int, auto=True)
    dept_cd = req(Str(10), unique=True)  # ERP 키
    dept_name = req(NStr(50))
    up_dept_cd = opt(Str(10))  # 맨 위 부서는 NULL
    biz_unit_cd = req(Str(10))
    sort_order = req(Int, default=0)  # 트리의 형제 순서
    head_emp_no = opt(Str(20))  # ERP 부서장 사원번호
    start_date = req(D)
    end_date = opt(D)
    use_yn = flag(True)
    gw_hide_yn = flag()  # 그룹웨어 칸: 조직도에서 숨김. 처음 받을 때 0


class OgEmp(Base, AuditMixin, ReceivedMixin):
    __tablename__ = "og_emp"
    emp_seq = pk(Int, auto=True)
    emp_no = req(Str(20), unique=True)  # 사원번호 또는 외부직원번호(X 머리). ERP 키
    emp_name = req(NStr(50))
    emp_name_en = opt(NStr(100))
    email = opt(Str(100))
    office_tel = opt(Str(30))
    dept_cd = opt(Str(10))  # 인사상 소속. 외부직원은 비어 있을 수 있다
    work_dept_cd = opt(Str(10))  # 실제 근무하는 부서
    grade_cd = opt(Code)  # ERP 2004
    duty_cd = opt(Code)  # ERP 2005
    job_cd = opt(Code)  # ERP 2006
    work_status = req(Code)  # ERP 2003
    employ_type = req(Code)  # ERP 2002
    emp_kind = req(Code)  # ERP 2001
    join_date = opt(D)
    retire_date = opt(D)
    ext_company_name = opt(NStr(100))  # 외부직원의 소속업체
    status_changed_at = opt(DT)  # 재직구분이 마지막으로 바뀐 수신 시각(og_status_changes)
