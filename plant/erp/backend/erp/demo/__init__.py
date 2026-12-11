"""시연 seed 실행기: `erp reset`이 기준 seed(`erp/seed.py`) 뒤에 돌린다(`--no-demo`로 끈다).

기준 seed(`erp/modules/*/seed/`)와 따로다. 테스트의 기본 DB(`tests/conftest.py`의 `app`)에는 들어가지 않는다.
시연 시나리오(`docs/설계/02-시연-시나리오.md`)의 사건을 그 날짜·시각·사람으로 **실제 처리**(화면의 저장·처리 버튼, 서비스 함수,
연동 수신 처리)를 불러 만든다. 표에 직접 INSERT하는 곳은 서비스가 없는 것뿐이고 그 파일 머리말에 적는다.

단계 파일은 `dNN_이름.py`. 파일마다

```python
ORDER = NN           # 실행 순서(파일 이름의 NN과 같게)
def run(s): ...      # s = SQLAlchemy 세션. 커밋하지 않는다
```

| 묶음 | 단계 | 내용 |
|---|---|---|
| 시연 1 | d10~d40 | 기준정보 보충, 프로젝트, WBS 수신, 실행예산과 결재 |
| 시연 2 | d50~d6x | 구매·전표 |
| 시연 3 | d7x~ | 생산·물류·품질·원가 결산 |

상대 시스템(PMS·MES·그룹웨어)이 실제로 보낸 통지의 본문은 `fixture/*.json` 견본이고 `erp/demo/peer.py`가 읽는다(`util.receive`가 견본에 있는 통지는 견본의 본문으로 받는다).
도우미는 `erp/demo/util.py`. 단계가 끝날 때마다 `util.mark_outbox_sent(s)`로 그때까지 쌓인 송신 대기 건을
과거에 이미 나간 것으로 닫는다(안 그러면 `erp worker`가 뜨자마자 2026년의 통지를 다른 시스템에 다시 보낸다).
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
import re
from types import ModuleType

from sqlalchemy.orm import Session

from plant_common import clock, codes
from plant_common import context as ctxmod
from plant_common.db.engine import bind_session

log = logging.getLogger("erp.demo")

_STEP = re.compile(r"^d\d{2}_")


def discover() -> list[ModuleType]:
    """`dNN_*.py` 단계 파일을 ORDER 순으로."""
    found = [importlib.import_module(f"{__name__}.{m.name}") for m in pkgutil.iter_modules(__path__) if _STEP.match(m.name)]
    return sorted(found, key=lambda mod: (getattr(mod, "ORDER", 999), mod.__name__))


def run_all(s: Session) -> list[str]:
    """시연 seed를 모두 돌린다. 기준 seed가 먼저 들어 있어야 한다. 커밋하지 않는다. 돈 단계 이름 목록을 돌려준다.

    그룹웨어는 가짜 응답(`FakeGw`)으로 돌린다(결재 연동의 동기 호출 IF-GW-02). 끝나면 원래 설정으로 되돌린다.
    """
    from plant_common.screen import autodiscover

    from ..modules.sy import appr
    from .util import mark_outbox_sent

    autodiscover("erp.modules")
    from .util import RECEIVED

    RECEIVED.clear()
    done: list[str] = []
    old_frozen = clock._frozen  # 시연 seed가 시계를 얼렸다 풀므로 부르기 전 상태로 돌린다
    appr.set_gw_client(appr.FakeGw())
    try:
        with ctxmod.use(user_seq=None, actor_kind="system", actor_label="시연 seed"), bind_session(s):
            for mod in discover():
                log.info("시연 seed %s", mod.__name__)
                mod.run(s)
                s.flush()
                mark_outbox_sent(s)
                codes.invalidate()
                done.append(mod.__name__)
    finally:
        appr.set_gw_client(None)
        clock.set_frozen(old_frozen)
    codes.invalidate()
    return done
