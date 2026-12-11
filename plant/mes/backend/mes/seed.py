"""seed 실행기.

seed는 묶음별 파일이다: `mes/modules/{약칭}/seed/sNNN_이름.py`. 파일마다

```python
ORDER = 300          # 실행 순서. 같은 값이면 모듈·파일 이름 순
def run(s): ...      # s = SQLAlchemy 세션. 커밋하지 않는다
```

순서 대역(구현 안내 8절): 100~199 운영 기준(코드·메뉴·권한·채번·설정·계정), 200~299 기준정보 견본(공장·작업반·조업시간 등),
300~399 사람(작업자·사용자·그룹 구성원), 400~ 02 -> 03 -> 04 -> 05 -> 06 순서의 기준 seed와 시연 seed
(문서마다 100 단위: 02는 400대, 03은 500대 …).
맨 끝(895~)은 ERP가 실제로 보낸 본문(`mes/demo_fixture/*.json`)을 받는 처리로 넣어 시연 DB를 ERP의 실제 송신과 맞추는 것이다(`md/seed/s895_erp_master.py`, `wo/seed/s900_demo_erp_rest.py`).
시연 자료(02~06의 생산계획·작업지시·실적·용접·검사 같은 거래 자료)를 넣는 파일은 `DEMO = True`를 단다. `uv run mes reset`은
그것까지 넣고(`--no-demo`로 뺀다), 테스트의 바탕 DB(`tests/conftest.py`)는 넣지 않는다 — 거래 자료가 깔려 있으면 "한 건"을 세는
시험이 흔들린다. 시연 자료의 시험은 `tests/demo/`가 `run_all(s, demo=True)`로 따로 한다. 01의 기준·사람 견본은 표시 없이 늘 들어간다.
파일을 더하면 자동으로 실행된다. 다른 묶음의 파일을 고치지 않는다. seed 파일이 하나도 없어도 돈다.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from types import ModuleType

from sqlalchemy.orm import Session

from plant_common import codes
from plant_common.context import use

log = logging.getLogger("mes.seed")


def discover(*, demo: bool = False) -> list[ModuleType]:
    import mes.modules as root

    found: list[ModuleType] = []
    for m in pkgutil.iter_modules(root.__path__):
        if not m.ispkg:
            continue
        pkg_name = f"mes.modules.{m.name}.seed"
        try:
            pkg = importlib.import_module(pkg_name)
        except ModuleNotFoundError as e:
            if e.name == pkg_name:
                continue
            raise
        for leaf in pkgutil.iter_modules(pkg.__path__):
            mod = importlib.import_module(f"{pkg_name}.{leaf.name}")
            if getattr(mod, "DEMO", False) and not demo:
                continue
            found.append(mod)
    return sorted(found, key=lambda mod: (getattr(mod, "ORDER", 999), mod.__name__))


def run_all(s: Session, *, demo: bool = False) -> list[str]:
    done = []
    with use(user_seq=None, actor_kind="system", actor_label="seed"):
        for mod in discover(demo=demo):
            mod.run(s)
            s.flush()
            if mod.__name__.endswith("codes"):
                codes.invalidate()
            done.append(mod.__name__)
    codes.invalidate()
    return done
