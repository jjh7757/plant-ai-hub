"""연동 계정 seed (PMS 01 5.14절). 인증키는 넣지 않는다 — 설치 때 `인증키 발급`·`인증키 입력`으로 만든다.

- 받음 `erp-to-pms`: ERP가 PMS를 부른다. 허용 IF-PMS-01, 02, 03, 04(WBS 가져오기 조회), 06, 07, 08, 09, 10.
- 받음 `hub-to-pms`(IF-AI-01·02), `hubx-to-pms`(IF-AI-11·12): AI 허브. 키는 설치 때 발급한다.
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
    # AI 허브(AI 02 1절): 읽기(운영 요약·계정 상태)와 실행(승인된 잠금 해제·비밀번호 재설정)을 계정으로 나눈다.
    ("허브", "받음", "hub-to-pms", "IF-AI-01,IF-AI-02,IF-AI-04", None),
    ("허브", "받음", "hubx-to-pms", "IF-AI-11,IF-AI-12", None),
]


def run(s):
    for peer, direction, account_id, allowed, url in ACCOUNTS:
        if s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).first() is not None:
            continue
        s.add(IfAccount(peer_system_cd=code("1201", peer, session=s), direction_cd=code("1202", direction, session=s),
                        account_id=account_id, allowed_if=allowed, base_url=url, use_yn=True))
