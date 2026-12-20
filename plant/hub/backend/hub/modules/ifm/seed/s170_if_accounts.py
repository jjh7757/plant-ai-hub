"""허브의 연동 계정 열네 개(AI 02 1절, RT 선판독 AI 09 4.1절). 키는 설치 때 넣는다(`hub ifkey issue|input`, `plant/tools/pair_systems.py`).

- 보냄 `hub-to-{sys}`: 읽기(IF-AI-01·02, ERP는 03도, 넷 모두 퇴직자 계정 대조 IF-AI-04, ERP·MES는 문서 대사 IF-AI-09도). 서명 키는 `HUB_ENC_KEY`로 묶는다(허브 서버가 푼다).
- 보냄 `hubx-to-{sys}`: 실행(IF-AI-11·12). 서명 키는 `HUB_EXEC_ENC_KEY`로 묶는다(`key_wrap = 실행`, 승인 실행기만 푼다).
- 받음 `backup-to-hub`(IF-AI-21·23), `ops-to-hub`(IF-AI-22·24·25·29), `mes-to-hub`(IF-AI-26).
- 보냄 `hub-to-mes`는 영상 가져오기(IF-AI-28, 읽기)도 한다. 보냄 `hubr-to-mes`: RT 선판독 결과(IF-AI-27, MES `qi_nde_ai`에만 쓴다).
- 보냄 `hub-to-ops`·`hubx-to-ops`: 조치 서버의 상태 읽기(IF-AI-31)와 조치(IF-AI-32, 실행 묶음. 02 9.8절).
"""

from __future__ import annotations

from plant_common.codes import code

from ..models import IfAccount

ORDER = 170

ACCOUNTS = [
    # (상대 시스템, 방향, 계정, 허용 인터페이스, 상대주소, 키 묶음)
    ("ERP", "보냄", "hub-to-erp", "IF-AI-01,IF-AI-02,IF-AI-03,IF-AI-04,IF-AI-09", "http://127.0.0.1:8100", "일반"),
    ("PMS", "보냄", "hub-to-pms", "IF-AI-01,IF-AI-02,IF-AI-04", "http://127.0.0.1:8200", "일반"),
    ("MES", "보냄", "hub-to-mes", "IF-AI-01,IF-AI-02,IF-AI-04,IF-AI-09,IF-AI-28", "http://127.0.0.1:8300", "일반"),
    ("그룹웨어", "보냄", "hub-to-gw", "IF-AI-01,IF-AI-02,IF-AI-04", "http://127.0.0.1:8400", "일반"),
    ("ERP", "보냄", "hubx-to-erp", "IF-AI-11,IF-AI-12", "http://127.0.0.1:8100", "실행"),
    ("PMS", "보냄", "hubx-to-pms", "IF-AI-11,IF-AI-12", "http://127.0.0.1:8200", "실행"),
    ("MES", "보냄", "hubx-to-mes", "IF-AI-11,IF-AI-12", "http://127.0.0.1:8300", "실행"),
    ("그룹웨어", "보냄", "hubx-to-gw", "IF-AI-11,IF-AI-12", "http://127.0.0.1:8400", "실행"),
    ("백업서버", "받음", "backup-to-hub", "IF-AI-21,IF-AI-23", None, "일반"),
    ("운영수집기", "받음", "ops-to-hub", "IF-AI-22,IF-AI-24,IF-AI-25,IF-AI-29", None, "일반"),
    ("MES", "받음", "mes-to-hub", "IF-AI-26", None, "일반"),
    ("MES", "보냄", "hubr-to-mes", "IF-AI-27", "http://127.0.0.1:8300", "일반"),
    ("조치서버", "보냄", "hub-to-ops", "IF-AI-31", "http://127.0.0.1:8700", "일반"),
    ("조치서버", "보냄", "hubx-to-ops", "IF-AI-32", "http://127.0.0.1:8700", "실행"),
]


def run(s):
    for peer, direction, acc, allowed, url, wrap in ACCOUNTS:
        s.add(IfAccount(peer_system=code("1024", peer, session=s), direction=code("1025", direction, session=s),
                        account_id=acc, allowed_if=allowed, base_url=url, use_yn=True, key_wrap=wrap))
