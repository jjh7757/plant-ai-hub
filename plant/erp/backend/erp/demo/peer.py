"""상대 시스템(PMS·MES·그룹웨어)이 **실제로 보낸** 본문 견본 (`fixture/*.json`).

받는 쪽 시연 seed가 "상대가 이런 것을 보냈다"를 손으로 지어내면 실제 송신과 어긋난다(`plant/docs/시연-자료-대조.md`).
상대 시스템의 시연 DB 연동 대기열(`if_outbox` 보냄 건)을 그대로 뽑아 두고(`plant/tools/refresh_fixtures.py`), ERP 시연 seed가
그 본문을 ERP의 수신 처리로 넣는다.

| 파일 | 뽑은 곳 | 인터페이스 |
|---|---|---|
| `fixture/pms_outbox.json` | PMS 시연 DB | IF-PMS-04(WBS)·IF-PMS-05(진척) |
| `fixture/mes_outbox.json` | MES 시연 DB | IF-MES-03(실적)·04(노무)·05(생산입고 대상·자재 식별 확인)·06(자재투입)·07(검사·부적합) |
| `fixture/gw_outbox.json` | 그룹웨어 시연 DB | IF-GW-03(결재 이벤트) |

상대 시연 seed를 고치면 견본을 다시 뽑는다: `python plant/tools/refresh_fixtures.py --until-stable`(네 시스템의 견본을 한 번에 뽑는다. 사용법은 그 도구 머리말).

시연 단계 파일은 두 가지로 쓴다.

1. **견본이 본문을 정한다**: `util.receive`가 받을 때 (인터페이스 번호, 키)가 견본에 있으면 단계 파일이 지은 본문 대신 견본의 본문을 받는다
   (`pick`). 단계 파일의 본문은 키와 받는 시각을 정하는 데만 쓴다. 상대가 만들지 않은 것은 견본에 없으므로 단계 파일이 지은 본문 그대로 받는다
   (지금은 없다. 2026-12-11까지는 1호기·P2의 실적이 그랬다 — 지금은 MES 시연 seed가 만든다).
2. **견본만 있는 것**: 단계 파일이 지어내지 않은 통지(IF-PMS-05 진척 통지 등)는 `rows`로 꺼내 `util.receive`로 넣는다.

`tests/demo/test_peer_fixture.py`가 견본의 모든 통지가 시연 seed에서 받아졌는지, 단계 파일이 지은 본문이 견본과 같은 값인지, 견본을 ERP가 한 번 더
받아도 ERP 자료가 달라지지 않는지 본다.
"""

from __future__ import annotations

import copy
import json
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURE_DIR = Path(__file__).parent / "fixture"
FILES = ("pms_outbox.json", "mes_outbox.json", "gw_outbox.json")

# 계정(받음). 인터페이스 번호의 시스템별.
ACCOUNT = {"PMS": "pms-to-erp", "MES": "mes-to-erp", "GW": "gw-to-erp"}


@lru_cache(maxsize=1)
def _all() -> tuple[dict, ...]:
    out: list[dict] = []
    for name in FILES:
        out += json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    return tuple(out)


def account_of(if_no: str) -> str:
    return ACCOUNT[if_no.split("-")[1]]


def rows(if_no: str) -> list[dict]:
    """그 인터페이스의 견본 행(`{seq, if_no, if_key, created_at, payload, …}`)을 상대 대기열 순서(`seq`)대로. 복사본이다."""
    return [copy.deepcopy(r) for r in _all() if r["if_no"] == if_no]


def path_of(row: dict) -> str | None:
    """견본 행이 간 주소를 ERP 수신 처리 등록 주소(`/erp/…`)로. 상대 대기열에 주소가 없으면 `None`(인터페이스 번호로 찾는다)."""
    p = row.get("path")
    return p[len("/if/v1"):] if p and p.startswith("/if/v1") else p


def key_of(if_no: str, p: Any) -> tuple | None:
    """같은 통지인지 가르는 키(연동 키 + 순번). 키 칸이 없으면 `None`."""
    if not isinstance(p, dict):
        return None
    try:
        if if_no == "IF-MES-03":
            return (p["result_no"], p.get("seq_no"))
        if if_no == "IF-MES-04":
            return (p["result_no"], p["emp_no"], p.get("result_seq_no"))
        if if_no == "IF-MES-05":
            return (p.get("tag_no") or p["result_no"], p.get("seq_no"))
        if if_no == "IF-MES-06":
            return (p["result_no"], p["item_no"], p.get("lot_no") or "", p.get("seq_no"))
        if if_no == "IF-MES-07":
            return (p.get("insp_no") or p["ncr_no"], p.get("seq_no"))
        if if_no == "IF-GW-03":
            return (p["appr_doc_id"], p["event_serl"])
        if if_no == "IF-PMS-04":
            return (p["baseline_no"],)
        if if_no == "IF-PMS-05":
            return (p["period_no"], p["report_date"], tuple(sorted(r["task_key"] for r in p.get("rows") or [])))
    except KeyError:
        return None
    return None


@lru_cache(maxsize=1)
def _index() -> dict[tuple, dict]:
    idx: dict[tuple, dict] = {}
    for r in _all():
        k = key_of(r["if_no"], r["payload"])
        if k is not None:
            idx.setdefault((r["if_no"], k), r)
    return idx


def find(if_no: str, p: Any) -> dict | None:
    """본문 `p`와 같은 통지의 견본 행. 없으면 `None`."""
    k = key_of(if_no, p)
    return _index().get((if_no, k)) if k is not None else None


def pick(if_no: str, p: Any) -> Any:
    """견본에 같은 통지가 있으면 그 본문(복사본)을, 없으면 `p`를 돌려준다."""
    r = find(if_no, p)
    return copy.deepcopy(r["payload"]) if r is not None else p


# ---------------------------------------------------------------- 값 대조(테스트·점검용)

def _num(v: Any) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def differences(own: Any, fix: Any, *, tol: Decimal = Decimal("0.00001"), path: str = "") -> list[str]:
    """`own`(단계 파일이 지은 본문)과 `fix`(견본)에서 **둘 다 가진 칸**의 값이 다른 곳. 숫자는 `tol` 안쪽이면 같다고 본다.
    한쪽에만 있는 칸과 단계 파일이 `None`으로 둔 칸은 보지 않는다(견본이 더 많이 가진다 — 이 칸들은 받을 때 견본의 값이 쓰인다)."""
    out: list[str] = []
    if isinstance(own, dict) and isinstance(fix, dict):
        for k in own.keys() & fix.keys():
            out += differences(own[k], fix[k], tol=tol, path=f"{path}.{k}" if path else k)
    elif isinstance(own, list) and isinstance(fix, list):
        if len(own) != len(fix):
            out.append(f"{path}: 길이 {len(own)} ≠ {len(fix)}")
        for i, (a, b) in enumerate(zip(own, fix)):
            out += differences(a, b, tol=tol, path=f"{path}[{i}]")
    elif own is None:
        pass  # 단계 파일이 비워 둔 칸은 견본이 채운다
    elif fix is None:
        out.append(f"{path}: {own!r} ≠ None")
    else:
        a, b = _num(own), _num(fix)
        if a is not None and b is not None:
            if abs(a - b) > tol:
                out.append(f"{path}: {own!r} ≠ {fix!r}")
        else:
            sa = str(own)[:19] if path.endswith("_at") else str(own)
            sb = str(fix)[:19] if path.endswith("_at") else str(fix)
            if sa != sb:
                out.append(f"{path}: {own!r} ≠ {fix!r}")
    return out
