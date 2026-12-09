"""seed 실행기.

seed는 묶음별 파일이다: `erp/modules/{약칭}/seed/{이름}.py`. 파일마다

```python
ORDER = 300          # 실행 순서. 같은 값이면 모듈·파일 이름 순
def run(s): ...      # s = SQLAlchemy 세션. 커밋하지 않는다
```

순서 대역: 100~199 운영 기준 seed(코드·메뉴·권한·채번·환경설정·관리자), 200~299 기준정보 기준 seed(품목자산분류·단위·분류),
300~399 조직 시연 seed(사업자·사업단위·부서), 400~499 인사 시연 seed(사원·발령·사용자),
500~599 기준 마스터 시연 seed(거래처·품목·창고), 600~ 다른 모듈(02~06).
파일을 더하면 자동으로 실행된다. 다른 묶음의 파일을 고치지 않는다.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from types import ModuleType

from sqlalchemy.orm import Session

from plant_common import codes
from plant_common.context import use

log = logging.getLogger("erp.seed")


def discover() -> list[ModuleType]:
    import erp.modules as root

    found: list[ModuleType] = []
    for m in pkgutil.iter_modules(root.__path__):
        if not m.ispkg:
            continue
        pkg_name = f"erp.modules.{m.name}.seed"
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
