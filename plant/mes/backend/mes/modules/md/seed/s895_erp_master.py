"""기준정보 견본 4: ERP가 실제로 보내는 기준정보 전체 (MES 개요 10절, 01 7.8·7.16절). `uv run mes reset`에만 들어간다.

앞선 견본(`s200`~`s330`)은 시연에 필요한 몇 건만 손으로 만들었다. 그런데 ERP는 같은 기준정보를 더 많이 가진다(품목 30개, 사원 10명, 거래처, 코드,
품목별 공정흐름·공정별 워크센터 …). MES가 "ERP에서 받았다"고 넣어 둔 것이 ERP의 실제 송신과 다르면, 두 시스템을 실제로 연결해 전체 동기화를 보냈을 때
MES 자료가 바뀌거나 작업지시·자재출고가 "기준정보 대기"로 보류된다. 그래서 **ERP가 실제로 만든 본문**(`mes/demo_fixture/erp_master.json`,
ERP 시연 DB의 IF-MES-01 대기열 전체를 `plant/tools/export_if_fixture.py`로 뽑은 것)을 MES 받는 처리(`md_receive`)로 한 번 더 넣어 부족한 것을 채운다.

- **다른 시연 seed가 모두 끝난 뒤에 돈다**(`ORDER = 895`). 앞선 견본·시연 seed가 만든 행의 순번(`item_seq`·`worker_seq` …)과 그 위에 쌓은 자료(데이터북·실적 …)가
  바뀌지 않게 하려는 것이다. 예: `wd/seed/s650_demo.py`가 용접봉 `CM-E7018-32`를 `item_seq` 15로 만든다. ERP 본문이 같은 키를 가리키면 ERP 값으로 덮고(값이 같아야
  한다), 나머지 행은 뒤에 더해진다.
- 같은 키가 여러 번 있으면 마지막 본문만 쓴다.
- 모든 행의 원천 변경시각(`changed_at`)은 `SEED_CHANGED_AT`(2026-01-01)로 바꿔 넣는다. ERP가 본문을 만든 시각(전체 동기화는 ERP를 reset한 시각)을
  그대로 두면, ERP를 나중에 고쳐 보냈을 때 "MES 것이 더 새롭다"며 건너뛰어질 수 있다.
- 보류·경고 없이 모두 들어가야 한다(부모가 앞에 오도록 묶음 순서를 `demo_util.MASTER_ORDER`로 맞춘다).

ERP 시연 seed를 고쳐 본문이 달라지면 견본을 다시 뽑는다:
`python plant/tools/export_if_fixture.py --db <ERP DB> --if IF-MES-01 --out plant/mes/backend/mes/demo_fixture/erp_master.json`
(전체 동기화 작업 `IF-MES-01.DAILY`를 full로 돌려 대기열에 쌓은 DB에서 뽑는다.)
"""

from __future__ import annotations

from mes.demo_util import load_fixture, receive_master, unfreeze
from mes.modules.md.seedkit import SEED_CHANGED_AT

ORDER = 895
DEMO = True


def run(s):
    out = receive_master(s, load_fixture("erp_master"), "2026-01-02 09:00", latest_only=True, changed_at=SEED_CHANGED_AT.isoformat())
    unfreeze()
    bad = [(b, r.warnings, r.held) for b, rs in out.items() for r in rs if r.warnings or r.held]
    if bad:
        raise RuntimeError(f"ERP 기준정보 견본이 깨끗하게 들어가지 않았습니다: {bad[:3]}")
