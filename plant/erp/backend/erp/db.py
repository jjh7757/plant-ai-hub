"""ERP의 선언형 Base와 모델 불러오기.

모델은 모듈마다 `erp/modules/{약칭}/models.py`에 있다. `load_models()`가 모두 불러와 `Base.metadata`에 올린다.
"""

from __future__ import annotations

import importlib
import pkgutil

from plant_common.db import make_base

Base = make_base()


def load_models() -> list[str]:
    import erp.modules as root

    loaded = []
    for m in pkgutil.iter_modules(root.__path__):
        if m.ispkg:
            try:
                importlib.import_module(f"erp.modules.{m.name}.models")
                loaded.append(m.name)
            except ModuleNotFoundError as e:
                if e.name != f"erp.modules.{m.name}.models":
                    raise
    return loaded
