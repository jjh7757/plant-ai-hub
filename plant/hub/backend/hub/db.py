"""허브의 선언형 Base와 모델 불러오기. 모델은 `hub/modules/{약칭}/models.py`에 있다."""

from __future__ import annotations

import importlib
import pkgutil

from plant_common.db import make_base

Base = make_base()


def load_models() -> list[str]:
    import hub.modules as root

    loaded = []
    for m in pkgutil.iter_modules(root.__path__):
        if m.ispkg:
            try:
                importlib.import_module(f"hub.modules.{m.name}.models")
                loaded.append(m.name)
            except ModuleNotFoundError as e:
                if e.name != f"hub.modules.{m.name}.models":
                    raise
    return loaded
