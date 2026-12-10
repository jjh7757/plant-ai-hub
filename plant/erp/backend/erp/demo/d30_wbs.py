"""시연 1-라. WBS 수신: PMS가 기준 계획을 저장할 때 보내는 IF-PMS-04 통지를 수신 처리 함수(`pj/interfaces/pms_wbs.py`)로 받는다.

| 일시 | 일 |
|---|---|
| 2026-03-16 10:00 | 초기계획 BL00 저장 통지 — 템플릿 `HRSG 제작(납품기준)`(STAGE 6개 + 호기 펼침) 113작업 |
| 2027-01-14 17:40 | 변경계획 BL01 저장 통지 — Catch-Up `CU-001` 반영(2호기 용접·RT와 그 뒤의 수압시험·최종검사·도장·출하 계획일이 바뀐다) |

본문은 PMS의 시연 seed가 만든 것과 **같다**: PMS worktree의 시연 seed를 메모리 DB에 돌려 `build_wbs_payload`(IF-PMS-04 송신 본문)로 뽑아
`erp/demo/data/pms_wbs.json`에 담았다(전체 113작업 × 2). 작업 키만 대조 문서 3.3절 규칙(`util.wbs_key`)으로 바꿨다: PMS 쪽 seed는 reset마다 키가
바뀌므로(대조 문서 4절 1번) 합칠 때 PMS가 이 규칙을 따른다. WBS 번호·이름·계획일·호기번호는 PMS 값 그대로다.

`4.5.2`·`4.5.3`은 2호기 고압 모듈 조립(헤더 취부)·용접이다(ERP 04의 작업지시가 이 키를 가리킨다). 3호기 용접의 번호는 PMS 본문이 정한 것을 따른다(`wbs_name`으로 찾는다).
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from ..modules.pj.models import PjWbs
from . import util as u

ORDER = 30

DATA = Path(__file__).parent / "data" / "pms_wbs.json"
ACCOUNT = "pms-to-erp"
PJT_NO = "HRS-260302-001"


def payload(baseline: str) -> dict:
    """저장된 PMS 본문(`pms_wbs.json`의 BL00·BL01)을 IF-PMS-04 본문 모양으로."""
    raw = json.loads(DATA.read_text(encoding="utf-8"))[baseline]
    return {**raw["head"], "tasks": raw["tasks"]}


def run(s) -> None:
    for baseline, at in (("BL00", "2026-03-16 10:00:05"), ("BL01", "2027-01-14 17:40:05")):
        res = u.receive(s, "IF-PMS-04", payload(baseline), account_id=ACCOUNT, at=at)
        assert not res.errors, res.errors
    # 작업 키 규칙이 지켜졌는지(합칠 때 PMS·MES·ERP 04가 같은 규칙으로 가리킨다)
    k = s.scalars(select(PjWbs.wbs_key).where(PjWbs.wbs_order == "4.5.3")).first()
    assert k == u.wbs_key(PJT_NO, "4.5.3"), k
