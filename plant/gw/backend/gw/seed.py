"""seed 실행기.

seed는 묶음별 파일이다: `gw/modules/{약칭}/seed/sNNN_이름.py`. 파일마다

```python
ORDER = 300          # 실행 순서. 같은 값이면 모듈·파일 이름 순
def run(s): ...      # s = SQLAlchemy 세션. 커밋하지 않는다
```

순서 대역(MES·ERP와 같은 방식): 100~199 운영 기준(코드·메뉴·권한·채번·설정·계정), 200~299 기준정보 견본,
300~399 사람(조직·사용자·그룹 구성원), 400~ 02 -> 03 -> 04의 기준 seed와 시연 seed(문서마다 100 단위).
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

log = logging.getLogger("gw.seed")


def discover() -> list[ModuleType]:
    import gw.modules as root

    found: list[ModuleType] = []
    for m in pkgutil.iter_modules(root.__path__):
        if not m.ispkg:
            continue
        pkg_name = f"gw.modules.{m.name}.seed"
        try:
            pkg = importlib.import_module(pkg_name)
        except ModuleNotFoundError as e:
            if e.name == pkg_name:
                continue
            raise
        for leaf in pkgutil.iter_modules(pkg.__path__):
            found.append(importlib.import_module(f"{pkg_name}.{leaf.name}"))
    return sorted(found, key=lambda mod: (getattr(mod, "ORDER", 999), mod.__name__))


def run_all(s: Session) -> list[str]:
    done = []
    with use(user_seq=None, actor_kind="system", actor_label="seed"):
        for mod in discover():
            mod.run(s)
            s.flush()
            if mod.__name__.endswith("codes"):
                codes.invalidate()
            done.append(mod.__name__)
    codes.invalidate()
    return done
