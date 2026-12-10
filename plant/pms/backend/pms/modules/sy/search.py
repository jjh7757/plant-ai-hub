"""통합 검색 (설계서 01 5.19절, 9.5절 `@search_provider`).

각 문서가 자기 종류의 검색 제공 처리를 등록한다. 01은 모아서 부르고, 결과 행의 프로젝트에 7.2절 판정을 **한 번 더** 건다
(제공 처리가 거르지 못했어도 새지 않게).

```python
from pms.modules.sy.search import search_provider

@search_provider("작업")                      # 결과 종류 이름(탭 이름): 프로젝트 / 작업 / 모듈 / 이슈 / 산출물 / 사람 …
def search_tasks(s, user_seq, q, limit):      # 종류마다 최대 `limit`(20)건
    return [{"title": "2호기 고압 모듈 용접", "pjt_seq": 7, "status": "진행", "modified_at": datetime(...),
             "link": {"program_id": "02-05", "cond": {"pjt_seq": 7}}}]
```

행의 칸: `title`(필수), `pjt_seq`(프로젝트에 속하면. 이 칸으로 접근 판정을 한다), `status`, `modified_at`, `link`
(`{program_id, key?, cond?}` — 바로가기). 그 밖의 칸은 그대로 둔다. 01은 `kind`, `pjt_no`, `pjt_name`을 채운다.
검색어는 기록하지 않는다(5.19절).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Invalid

from .access import visible_projects
from .models import SyDept, SyUser

PER_KIND_LIMIT = 20
MIN_QUERY_LEN = 2

Provider = Callable[[Session, int, str, int], list[dict]]
PROVIDERS: dict[str, Provider] = {}


def search_provider(kind: str):
    """결과 종류 하나의 검색 제공 처리를 등록한다. `(s, user_seq, q, limit) -> [행…]`."""

    def deco(fn: Provider) -> Provider:
        if kind in PROVIDERS and PROVIDERS[kind].__module__ != fn.__module__:
            raise ValueError(f"검색 종류 '{kind}'의 제공 처리가 이미 등록되어 있습니다.")
        PROVIDERS[kind] = fn
        return fn

    return deco


def kinds() -> list[str]:
    """등록된 결과 종류(프로젝트 → 작업 → 모듈 → 이슈 → 산출물 → 사람 순, 그 밖의 종류는 뒤에)."""
    order = ["프로젝트", "작업", "모듈", "이슈", "산출물", "사람"]
    return sorted(PROVIDERS, key=lambda k: (order.index(k) if k in order else len(order), k))


def check_query(q: str | None) -> str:
    text = (q or "").strip()
    if len(text) < MIN_QUERY_LEN:
        raise Invalid(f"검색어는 {MIN_QUERY_LEN}글자 이상 넣으십시오.")
    return text


def run_search(s: Session, user: Any, q: str, kind: str | None = None) -> dict[str, list[dict]]:
    """등록된 제공 처리를 모두(또는 `kind` 하나만) 불러 `{종류: [행…]}`을 돌려준다. 종류마다 최대 20건.

    `user`는 `Principal`이나 `user_seq`. 행의 `pjt_seq`가 사용자가 볼 수 없는 프로젝트면 그 행을 뺀다(5.19절)."""
    user_seq = int(getattr(user, "user_seq", user))
    text = check_query(q)
    out: dict[str, list[dict]] = {}
    for k in ([kind] if kind else kinds()):
        fn = PROVIDERS.get(k)
        if fn is None:
            continue
        rows = [dict(r) for r in (fn(s, user_seq, text, PER_KIND_LIMIT) or [])]
        out[k] = _filter_visible(s, user_seq, rows)[:PER_KIND_LIMIT]
        for r in out[k]:
            r["kind"] = k
    return out


def _filter_visible(s: Session, user_seq: int, rows: list[dict]) -> list[dict]:
    from ..pj.models import PjProject

    ids = {r["pjt_seq"] for r in rows if r.get("pjt_seq") is not None}
    ok: set[int] = set()
    info: dict[int, tuple[str, str]] = {}
    if ids:
        ok = set(s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_seq.in_(ids),
                                                           PjProject.pjt_seq.in_(visible_projects(s, user_seq)))))
        for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(ok or [-1]))):
            info[p.pjt_seq] = (p.erp_pjt_no, p.pjt_name)
    out = []
    for r in rows:
        pj = r.get("pjt_seq")
        if pj is not None:
            if pj not in ok:
                continue
            r["pjt_no"], r["pjt_name"] = info.get(pj, (None, None))
        out.append(r)
    return out


# ---------------------------------------------------------------- 01이 제공하는 종류: 사람


@search_provider("사람")
def search_people(s: Session, user_seq: int, q: str, limit: int) -> list[dict]:
    """이름·사번·부서 이름에 검색어가 든 재직자(5.19절). 시스템 계정과 삭제된 사용자는 뺀다. 협력업체 계정에는 직원 명단을 주지 않는다(8.5절, 코드도움 `user`와 같다)."""
    me = s.get(SyUser, user_seq)
    if me is None or me.user_kind_cd == code("1005", "협력업체", session=s):
        return []
    like = f"%{q}%"
    working = code("1001", "재직", session=s)
    system_kind = code("1005", "시스템", session=s)
    stmt = (select(SyUser, SyDept.dept_name).outerjoin(SyDept, SyDept.dept_seq == SyUser.dept_seq)
            .where(SyUser.emp_status_cd == working, SyUser.is_deleted == False, SyUser.user_kind_cd != system_kind,  # noqa: E712
                   (SyUser.user_name.like(like)) | (SyUser.emp_no.like(like)) | (SyDept.dept_name.like(like)))
            .order_by(SyUser.user_name, SyUser.user_seq).limit(limit))
    rows = []
    for u, dept_name in s.execute(stmt):
        rows.append({"title": f"{u.user_name} ({u.emp_no or u.login_id})", "status": dept_name or "부서 미확인",
                     "modified_at": u.updated_at, "user_seq": u.user_seq, "link": None})
    return rows
