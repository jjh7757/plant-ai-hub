"""연동 계정 seed (MES 01 5.30절 규칙, 3.5절).

- 받음 `erp-to-mes`: ERP가 MES를 부를 때(IF-MES-01, 02, 08, 09).
- 보냄 `mes-to-erp`: MES가 ERP를 부를 때(IF-MES-03~07, IF-MES-09의 ERP 파일 조회). 상대 주소는 ERP 개발 서버(8100).
- 계정ID와 허용 인터페이스는 ERP seed(`plant/erp/backend/erp/modules/sy/seed/s190_if_accounts_admin.py`의 MES 두 줄)와 짝이다.
- AI 허브(AI 02 1절, AI 09 4.1절): 받음 `hub-to-mes`(IF-AI-01·02, RT 영상 가져오기 IF-AI-28), 받음 `hubx-to-mes`(IF-AI-11·12), 받음 `hubr-to-mes`(RT 선판독 결과 IF-AI-27, `qi_nde_ai`에만 쓴다),
  보냄 `mes-to-hub`(RT 선판독 요청 IF-AI-26, 상대 주소는 허브 개발 서버 8500). 이 seed는 `reset`에서만 돌고 이미 있는 계정은 건드리지 않는다 — 기존 DB는 `reset`하거나 01-30에서 직접 고친다.
- **인증키는 넣지 않는다.** 설치 때 01-30에서 [인증키발급](받음)·[인증키입력](보냄)으로 넣는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import IfAccount

ORDER = 170

# (방향, 계정ID, 허용 인터페이스, 상대 주소)
ACCOUNTS = [  # (방향, 계정ID, 허용 인터페이스, 상대 주소[, 상대시스템 이름(기본 ERP)])
    ("받음", "erp-to-mes", "IF-MES-01,IF-MES-02,IF-MES-08,IF-MES-09", None),
    ("보냄", "mes-to-erp", "IF-MES-03,IF-MES-04,IF-MES-05,IF-MES-06,IF-MES-07,IF-MES-09", "http://127.0.0.1:8100"),
    # AI 허브(AI 02 1절): 읽기(운영 요약·계정 상태)와 실행(승인된 잠금 해제·비밀번호 재설정)을 계정으로 나눈다. 허브는 계정 ID로 고른다.
    ("받음", "hub-to-mes", "IF-AI-01,IF-AI-02,IF-AI-04,IF-AI-09,IF-AI-28", None, "허브"),
    ("받음", "hubx-to-mes", "IF-AI-11,IF-AI-12", None, "허브"),
    # RT 선판독(AI 09 4.1절): 허브가 결과를 쓰는 계정은 `qi_nde_ai` 말고는 아무 표도 못 바꾸는 IF-AI-27 하나만 허용한다. MES가 요청을 보내는 `mes-to-hub`의
    # 상대 주소는 허브 개발 서버(8500). 영상 가져오기(IF-AI-28)는 읽기 계정 `hub-to-mes`가 한다(허용 목록에 더했다).
    ("받음", "hubr-to-mes", "IF-AI-27", None, "허브"),
    ("보냄", "mes-to-hub", "IF-AI-26", "http://127.0.0.1:8500", "허브"),
]


def add_if_account(s, direction: str, account_id: str, allowed_if: str, base_url: str | None = None,
                   peer: str = "ERP") -> IfAccount:
    """연동 계정 한 줄. 이미 있으면 그대로 둔다(키·화면에서 바꾼 값을 seed가 덮지 않게)."""
    a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).first()
    if a is not None:
        return a
    a = IfAccount(peer_system=code("1518", peer, session=s), direction=code("1517", direction, session=s),
                  account_id=account_id, allowed_if=allowed_if, base_url=base_url, use_yn=True)
    s.add(a)
    s.flush()
    return a


def run(s):
    for direction, account_id, allowed, base_url, *peer in ACCOUNTS:
        add_if_account(s, direction, account_id, allowed, base_url, *peer)
