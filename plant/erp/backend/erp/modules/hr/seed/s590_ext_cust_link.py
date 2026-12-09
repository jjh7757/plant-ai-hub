"""외부직원의 소속업체 연결 (시연 시나리오 2·3절): 송지호(`X250031`) → 거래처 `한울산업(주)`.

거래처는 기준 마스터 시연 seed(500대)가 만들기 때문에 사원 seed(400대)에서는 이을 수 없다. 거래처가 없으면(그 seed가 없을 때)
아무것도 하지 않는다. 외부직원등록 화면은 소속업체가 필수지만 seed는 화면을 거치지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from ...da.models import DaCust
from ..models import HrEmp

ORDER = 590

LINKS = [("X250031", "한울산업(주)")]


def run(s):
    for emp_no, cust_name in LINKS:
        cust = s.scalars(select(DaCust).where(DaCust.cust_name == cust_name)).first()
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first()
        if cust is not None and emp is not None:
            emp.cust_seq = cust.cust_seq
