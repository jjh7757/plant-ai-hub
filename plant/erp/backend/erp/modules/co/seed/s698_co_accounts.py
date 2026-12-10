"""05의 계정과목(`ac_account`)을 가리키는 원가 기준 seed: 원가계정(3.4절), 원가계정범위(3.4절), 원가전표대체계정(3.5절),
그리고 재무제표 양식 아래에 매다는 계정 행.

05의 seed가 이 파일보다 먼저(ORDER 698 미만) 계정과목을 넣어야 한다. 05의 테이블이 없거나 비어 있으면
`RuntimeError`로 멈춘다(05 모듈과 합치기 전에는 `SKIPPED`에 이유를 남기고 넘어갔으나, 합친 뒤에는 조용히 비는 일이 없도록 바꿨다. `SKIPPED`는 이제 늘 비어 있다).
05 모듈을 import하지 않고 `Base.metadata`에서 `ac_account`를 이름으로 찾아 읽는다.

- 원가계정범위는 설계서 3.4절의 계정 목록 대신 05 3.1절의 `원가관리계정유형`(재료비·노무비·경비)이 붙은 계정 전부로 만든다.
  3.4절은 노무비 2개·경비 6개만 적었으나 02 3.5절의 예산구조가 상여금·잡급·소모품비·운반비·외주용역비도 매달기 때문이다
  (그 계정이 범위에서 빠지면 7.10절 "원가계정이 없는 원가 범위 계정이 전표에 쓰였는가" 오류가 난다). 보고에 적었다.
- 원가계정 이름은 3.4절 규칙 그대로 `재무 계정 이름 + (비용구분)`이다. 예: `(제)급여(제조)`. 02·05 문서의 `급여(제조)`와 다르다(보고).
- 판매관리비계정·매출액계정은 2차(3.4절)라 손익계산서 양식의 항목 아래 계정 행만 매달고 원가계정·범위는 만들지 않는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from ....db import Base
from ..models import CoAcctScope, CoCostAcct, CoProfitStruct, CoProfitStructRow, CoSlipAcct

ORDER = 698

SKIPPED: list[str] = []

COST_KINDS = ("재료비", "노무비", "경비")
# 제조원가명세서 항목 row_seq (s630_co_base.FS_COST)
COST_ROW = {"재료비": 1, "노무비": 2, "경비": 3}
SCOPE_KIND = {"재료비": "재료비", "노무비": "노무비계정", "경비": "경비계정"}

# (원가전표 사용계정항목, 계정과목 이름, 짝이 되는 재고 계정 이름)
SLIP_ACCTS = [
    ("재료비집합계정", "재료비집합계정", None),
    ("노무비집합계정", "노무비집합계정", None),
    ("경비집합계정", "경비집합계정", None),
    ("제품 제조원가계정", "제품제조원가", None),
    ("제품의 재공품계정", "재공품", None),
    ("프로젝트 재공품계정", "재공품", None),
    ("프로젝트 매출원가계정", "제품매출원가", None),
    ("프로젝트 재료비계정(원재료)", "원재료비", "원재료"),
    ("프로젝트 재료비계정(부재료)", "부재료비", "부재료"),
]


def _accounts(s) -> list[dict]:
    t = Base.metadata.tables.get("ac_account")
    if t is None:
        raise RuntimeError("06 seed: ac_account 테이블이 없습니다(05 모듈이 있어야 합니다).")
    needed = {"acct_seq", "acct_code", "acct_name", "cost_type", "cost_acct_kind"}
    if not needed <= set(t.c.keys()):
        raise RuntimeError(f"06 seed: ac_account에 칸이 없습니다: {sorted(needed - set(t.c.keys()))}")
    rows = s.execute(select(*(t.c[c] for c in sorted(needed))).order_by(t.c.acct_code)).mappings().all()
    if not rows:
        raise RuntimeError("06 seed: ac_account가 비어 있습니다. 05의 계정 seed(ac/seed/s610…)가 이 파일(ORDER 698)보다 먼저 돌아야 합니다.")
    return [{**r, "kind": code_name(r["cost_acct_kind"], session=s)} for r in rows]


def _next_row(s, struct_seq: int) -> int:
    return int(s.scalar(select(func.max(CoProfitStructRow.row_seq)).where(CoProfitStructRow.struct_seq == struct_seq)) or 0) + 1


def _struct(s, fs_kind: str) -> CoProfitStruct:
    return s.scalars(select(CoProfitStruct).where(CoProfitStruct.fs_kind == fs_kind, CoProfitStruct.is_default == True)).one()  # noqa: E712


def _hang(s, struct: CoProfitStruct, parent_row: int, acct: dict) -> None:
    seq = _next_row(s, struct.struct_seq)
    s.add(CoProfitStructRow(struct_seq=struct.struct_seq, row_seq=seq, parent_row_seq=parent_row, item_kind="계정과목",
                            item_name=acct["acct_name"], acct_seq=acct["acct_seq"], sign=1, sort_no=seq))
    s.flush()


def run(s):
    accts = _accounts(s)
    by_name = {a["acct_name"]: a for a in accts}
    cost_form, pl_form = _struct(s, "제조원가명세서"), _struct(s, "손익계산서")

    for a in accts:
        if a["kind"] not in COST_KINDS:
            continue
        suffix = code_name(a["cost_type"], session=s) or "제조"
        s.add(CoCostAcct(cost_acct_name=f"{a['acct_name']}({suffix})", acct_seq=a["acct_seq"], cost_type=a["cost_type"],
                         cost_elem=code("8003", a["kind"], session=s), name_changed=False, reg_date=clock.today(),
                         is_outsource="외주가공비" in a["acct_name"]))  # 외주가공비 구분 칸의 처음 값(조회는 이 칸을 읽는다)
        _hang(s, cost_form, COST_ROW[a["kind"]], a)
        if a["kind"] == "재료비":
            s.add(CoAcctScope(fs_kind="제조원가명세서", struct_seq=cost_form.struct_seq, scope_kind="재료비", fs_row_seq=None,
                              acct_seq=a["acct_seq"], cost_type=a["cost_type"]))
    for kind in ("노무비", "경비"):
        s.add(CoAcctScope(fs_kind="제조원가명세서", struct_seq=cost_form.struct_seq, scope_kind=SCOPE_KIND[kind],
                          fs_row_seq=COST_ROW[kind], acct_seq=None, cost_type=code("3001", "제조", session=s)))
    # 손익계산서 양식 아래 계정(재무제표조회). 2차 범위(판매관리비계정)는 원가계정을 만들지 않는다
    for name, row in (("제품매출", 1), ("용역매출", 1), ("제품매출원가", 2)):
        if name in by_name:
            _hang(s, pl_form, row, by_name[name])
    for a in accts:
        if a["kind"] == "판매관리비":
            _hang(s, pl_form, 4, a)
    s.add(CoAcctScope(fs_kind="손익계산서", struct_seq=pl_form.struct_seq, scope_kind="판매관리비계정", fs_row_seq=4,
                      acct_seq=None, cost_type=code("3001", "판관", session=s)))

    for item_code, acct_name, inv_name in SLIP_ACCTS:
        a = by_name.get(acct_name)
        if a is None:
            raise RuntimeError(f"06 seed: 원가전표대체계정 {item_code}의 계정과목 '{acct_name}'이 05 seed에 없습니다.")
        inv = by_name.get(inv_name) if inv_name else None
        s.add(CoSlipAcct(company_seq=1, fs_kind="제조원가명세서", item_code=item_code, use_yn=True,
                         inv_acct_seq=inv["acct_seq"] if inv else None, acct_seq=a["acct_seq"], cost_type=a["cost_type"]))
    s.flush()
