"""seed 실행기. 파일은 `hub/modules/{약칭}/seed/{이름}.py`이고 파일마다 `ORDER`와 `run(s)`가 있다(ERP `seed.py`와 같다).
`DEMO = True`인 파일은 시연 seed라 `hub reset --no-demo`에서는 넣지 않는다."""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

from sqlalchemy.orm import Session

from plant_common import codes
from plant_common.context import use


def discover() -> list[ModuleType]:
    import hub.modules as root

    found: list[ModuleType] = []
    for m in pkgutil.iter_modules(root.__path__):
        if not m.ispkg:
            continue
        pkg_name = f"hub.modules.{m.name}.seed"
        try:
            pkg = importlib.import_module(pkg_name)
        except ModuleNotFoundError as e:
            if e.name == pkg_name:
                continue
            raise
        for leaf in pkgutil.iter_modules(pkg.__path__):
            found.append(importlib.import_module(f"{pkg_name}.{leaf.name}"))
    return sorted(found, key=lambda mod: (getattr(mod, "ORDER", 999), mod.__name__))


def run_all(s: Session, *, demo: bool = True) -> list[str]:
    done = []
    with use(user_seq=None, actor_kind="system", actor_label="seed"):
        for mod in discover():
            if getattr(mod, "DEMO", False) and not demo:
                continue
            mod.run(s)
            s.flush()
            if mod.__name__.endswith("codes"):
                codes.invalidate()
            done.append(mod.__name__)
    codes.invalidate()
    return done
