"""seed 실행기.

seed는 묶음별 파일이다: `pms/modules/{약칭}/seed/sNNN_이름.py`. 파일마다

```python
ORDER = 300          # 실행 순서. 같은 값이면 모듈·파일 이름 순
def run(s): ...      # s = SQLAlchemy 세션. 커밋하지 않는다
```

순서 대역(구현 안내 3절): 100~199 01 기준(코드·그룹·메뉴·설정·예약 작업·알림 규칙·연동 계정·시스템 계정),
200~ 02 기준, 300~ 03 기준, 400~ 04 기준, 500~ 05 기준, 600~ 06 기준, 800~899 시연 조직·사용자, 900~ 시연 프로젝트.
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

log = logging.getLogger("pms.seed")


def discover() -> list[ModuleType]:
    import pms.modules as root

    found: list[ModuleType] = []
    for m in pkgutil.iter_modules(root.__path__):
        if not m.ispkg:
            continue
        pkg_name = f"pms.modules.{m.name}.seed"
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
            codes.invalidate()
            done.append(mod.__name__)
    codes.invalidate()
    return done
