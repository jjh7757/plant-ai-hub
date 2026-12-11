"""연동 계정 seed (PMS 01 5.14절). 인증키는 넣지 않는다 — 설치 때 `인증키 발급`·`인증키 입력`으로 만든다.

- 받음 `erp-to-pms`: ERP가 PMS를 부른다. 허용 IF-PMS-01, 02, 03, 04(WBS 가져오기 조회), 06, 07, 08, 09, 10.
- 보냄 `pms-to-erp`: PMS가 ERP를 부른다. IF-PMS-04(기준선 저장 통지), IF-PMS-05(진척 통지). 상대 주소는 ERP(8100).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import IfAccount

ORDER = 160

ACCOUNTS = [
    ("ERP", "받음", "erp-to-pms",
     "IF-PMS-01,IF-PMS-02,IF-PMS-03,IF-PMS-04,IF-PMS-06,IF-PMS-07,IF-PMS-08,IF-PMS-09,IF-PMS-10", None),
    ("ERP", "보냄", "pms-to-erp", "IF-PMS-04,IF-PMS-05", "http://127.0.0.1:8100"),
]


def run(s):
    for peer, direction, account_id, allowed, url in ACCOUNTS:
        if s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).first() is not None:
            continue
        s.add(IfAccount(peer_system_cd=code("1201", peer, session=s), direction_cd=code("1202", direction, session=s),
                        account_id=account_id, allowed_if=allowed, base_url=url, use_yn=True))
