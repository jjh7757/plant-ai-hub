"""시스템 모델과 공용 기능의 이름 대응.

공용 기능은 `state`, `direction` 같은 **논리 이름**으로 칸을 다루고,
시스템은 자기 컬럼 이름을 알려 준다. ERP는 `if_outbox.state`, PMS는 `if_outbox.state_cd`처럼
이름이 달라도 같은 코드가 돈다.

```python
Binding(PmsOutbox, state="state_cd", direction="direction_cd", sec_grade="sec_grade_cd")
Binding(PmsSession, company_seq=None)     # None = 그 시스템에는 이 칸이 없다
```
이름을 주지 않은 논리 이름은 같은 이름의 속성을 찾는다.
"""

from __future__ import annotations

from typing import Any


class Binding:
    def __init__(self, model: type, **names: str | None):
        self.model = model
        self.names = names

    def attr_name(self, logical: str) -> str | None:
        if logical in self.names:
            return self.names[logical]
        return logical if hasattr(self.model, logical) else None

    def has(self, logical: str) -> bool:
        return self.attr_name(logical) is not None

    def col(self, logical: str):
        name = self.attr_name(logical)
        if name is None:
            raise AttributeError(f"{self.model.__name__}에 '{logical}' 칸이 대응되어 있지 않습니다.")
        return getattr(self.model, name)

    def get(self, obj: Any, logical: str, default: Any = None) -> Any:
        name = self.attr_name(logical)
        return getattr(obj, name, default) if name else default

    def set(self, obj: Any, logical: str, value: Any) -> None:
        name = self.attr_name(logical)
        if name is not None:
            setattr(obj, name, value)

    def new(self, **values: Any) -> Any:
        obj = self.model()
        for k, v in values.items():
            self.set(obj, k, v)
        return obj

    @property
    def table_name(self) -> str:
        return self.model.__tablename__
