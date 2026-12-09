"""아직 본문을 만들지 않은 "다른 모듈이 부르는 처리"의 표시.

모듈의 바탕(테이블·기준 seed·처리 서명)을 먼저 만들고 본문은 다음 묶음에서 채운다. 그 사이에 다른 모듈이
그 처리를 불러도 죽지 않게, 서명만 있는 처리에 `@pending(기본값)`을 단다. 부르면 기본값을 돌려주고
`CALLS`에 불린 횟수를 남긴다.

```python
@pending(default=0)
def wk_count_refs(s, task_seqs: list[int]) -> int:
    \"\"\"03 9.2절: …(입력·출력·부르는 쪽을 적는다)\"\"\"
```

- 본문을 만들면 `@pending`을 뗀다. 1차가 끝났을 때 `PENDING`은 비어 있어야 한다(`tests/test_pending.py`가 본다).
- 기본값은 "아무 일도 없었다"에 해당하는 값이다(건수 0, 빈 목록, None). 호출할 수 있는 값을 주면 부를 때마다 새로 만든다
  (`default=list`, `default=dict`).
- 단순 조회처럼 지금 바로 만들 수 있는 처리에는 달지 않고 본문을 쓴다.
"""

from __future__ import annotations

import functools
from collections import Counter
from collections.abc import Callable
from typing import Any

PENDING: dict[str, Callable[..., Any]] = {}
CALLS: Counter[str] = Counter()


def pending(default: Any = None):
    def deco(fn):
        name = f"{fn.__module__}.{fn.__qualname__}"

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            CALLS[name] += 1
            return default() if callable(default) else default

        wrapper.__pending__ = True
        PENDING[name] = wrapper
        return wrapper

    return deco
