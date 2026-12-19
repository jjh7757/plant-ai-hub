"""시연 1-라. WBS·진척 수신: PMS가 기준 계획을 저장할 때 보내는 IF-PMS-04 통지를 수신 처리 함수(`pj/interfaces/pms_wbs.py`)로, 작업을 승인할 때와 매주 보고차수를
마감할 때 보내는 IF-PMS-05 통지를 `pj/interfaces/pms_progress.py`로 받는다.

| 일시 | 일 |
|---|---|
| 2026-02-16 10:00 | 초기계획 BL00 저장 통지 — 템플릿 `HRSG 제작(납품기준)`(STAGE 6개 + 호기 펼침) 113작업 |
| 2026-12-14 17:40 | 변경계획 BL01 저장 통지 — Catch-Up `CU-001` 반영(2호기 용접·RT와 그 뒤의 수압시험·최종검사·도장·출하 계획일이 바뀐다) |

본문은 PMS 시연 DB의 연동 대기열이 실제로 만든 IF-PMS-04 2건과 IF-PMS-05 45건(`fixture/pms_outbox.json`, `peer.py`)이다. 작업 키는 대조 문서 3.3절 규칙
(`util.wbs_key`)이고 PMS 쪽 seed가 그 규칙으로 만든 키가 그대로 실려 온다. WBS 번호·이름·계획일·호기번호, 보고차수·보고일·작업별 계획/실적 진척률도 PMS 값 그대로다.

**받는 순서: WBS(BL00 → BL01)를 먼저 모두 받고, 그 뒤에 진척 통지 45건을 상대 대기열 순서(`seq`)대로 받는다.** 받는 시각은 각 통지의 PMS 시각(`created_at`) 5초 뒤다
(통지마다 "그 시각의 일"이라 PMS 대기열은 시각순이 아니다). 진척 통지의 프로젝트 계획진척률은 받을 때의 WBS(작업 계획일·가중치)로 ERP가 계산하는데, ERP는 옛 기준 계획의
WBS 통지를 늦게 와도 반영하지 않으므로(`wbs_services.receive_wbs`) 상대의 대기열을 한 번 더 받으면 최신 WBS(BL01) 기준으로 다시 계산된다. 처음부터 BL01 기준으로 받아 두어
다시 받아도 값이 같다(`tests/demo/test_peer_fixture.py`). 그래서 2026년 보고도 BL01 계획일로 계산된 값이다(BL00으로 계산하면 계획진척률이 0.01~0.2 낮다).
진척 통지의 줄 작업 키는 모두 ERP WBS에 있다(경고 없음). 결과는 프로젝트진척보고(`FrmWPJProgress`)의 보고서 21건·줄 88건이다(보고차수는 기준 seed의 주 단위 보고주기).

`4.5.2`·`4.5.3`은 2호기 고압 모듈 조립(헤더 취부)·용접이다(ERP 04의 작업지시가 이 키를 가리킨다). 3호기 용접의 번호는 PMS 본문이 정한 것을 따른다(`wbs_name`으로 찾는다).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from ..modules.pj.models import PjWbs
from . import peer
from . import util as u

ORDER = 30

ACCOUNT = "pms-to-erp"
PJT_NO = "HRS-260202-001"


def run(s) -> None:
    rows = sorted(peer.rows("IF-PMS-04"), key=lambda r: r["seq"]) + sorted(peer.rows("IF-PMS-05"), key=lambda r: r["seq"])
    for r in rows:
        res = u.receive(s, r["if_no"], r["payload"], account_id=ACCOUNT, at=u.dt(r["created_at"][:19]) + timedelta(seconds=5))
        assert not res.errors and not res.warnings, (r["if_no"], r["if_key"], res.errors, res.warnings)
    # 작업 키 규칙이 지켜졌는지(합칠 때 PMS·MES·ERP 04가 같은 규칙으로 가리킨다)
    k = s.scalars(select(PjWbs.wbs_key).where(PjWbs.wbs_order == "4.5.3")).first()
    assert k == u.wbs_key(PJT_NO, "4.5.3"), k
