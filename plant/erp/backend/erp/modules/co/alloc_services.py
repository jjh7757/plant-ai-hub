"""배부 설정 화면 둘의 처리 (ERP 06 5.9·5.12절, 3.7절, 7.4·7.6·7.11절).

- 프로젝트제조배부방법등록(`FrmWCOPjtAllocMethod`): 배부방법(머리 `co_alloc_method`) + 명세(`co_alloc_method_row`).
- 프로젝트별호기배부기준등록(`FrmWCOUnitAllocBasis`): `co_unit_alloc_basis`. 결산(호기 배부)이 읽는 `effective_unit_basis`도 여기 둔다.
- 이 파일은 다른 모듈의 테이블을 읽기만 한다. 결산 처리가 쓰는 입력이므로 마감된 달 규칙(7.11절)을 한 곳(`assert_method_open`·`assert_unit_basis_open`)에서 지킨다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid

from ..da.models import DaBizUnit
from ..pj.models import PjContractItem, PjProject, PjUnit
from . import services
from .master_services import get_env
from .models import CoAllocBasis, CoAllocMethod, CoAllocMethodRow, CoClose, CoCloseRun, CoCostAcct, CoCostCenter, CoUnitAllocBasis

# ------------------------------------------------------------------ 상수 (3.7절)

STEP_TITLE = {
    1: "1. 프로젝트공통 → 프로젝트간접/직접 배부방법등록",
    2: "2. 프로젝트간접 → 프로젝트직접 배부방법등록",
}
SENDER_CLASS = {1: "프로젝트공통", 2: "프로젝트간접"}
RECEIVER_CLASSES = {1: ("프로젝트간접", "프로젝트직접"), 2: ("프로젝트직접",)}
METHODS = ("자원동인법", "직접원가법", "지정법")  # 8008 중 프로젝트 배부가 쓰는 것(정율법은 표준 제조원가, 2차)
HUNDRED = Decimal("100")


def unreg_title(step: int) -> str:
    return f"미등록 {SENDER_CLASS[step]} 코스트센터"


def pjt_scope(s: Session) -> str:
    return code("8004", "PJT", session=s)


# ------------------------------------------------------------------ 마감·결산 실행 (7.11절)

def last_closed_ym(s: Session, acc_unit_seq: int | None) -> str | None:
    """프로젝트 제조원가마감이 된 가장 늦은 원가연월(없으면 None)."""
    return s.scalar(select(func.max(CoClose.yyyymm)).where(CoClose.acc_unit_seq == acc_unit_seq, CoClose.close_kind == pjt_scope(s),
                                                            CoClose.is_closed == True))  # noqa: E712


def assert_method_open(s: Session, acc_unit_seq: int, yyyymm: str) -> None:
    """5.9절 규칙 ⑤: 마감된 달의 배부방법은 고칠 수 없다."""
    if services.is_cost_closed(s, yyyymm=yyyymm, acc_unit_seq=acc_unit_seq):
        raise Conflict(f"{yyyymm}은 프로젝트 제조원가마감된 달입니다. 배부방법을 입력·수정·삭제하거나 전월 데이터를 가져올 수 없습니다.")


def run_note(s: Session, acc_unit_seq: int, yyyymm: str) -> str:
    """결산이 이미 실행된 달(진행중·완료)에 입력을 바꾸면 결산 결과가 낡는다. 막지는 않고 저장 응답에 알린다(7.11절)."""
    run = s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == acc_unit_seq, CoCloseRun.yyyymm == yyyymm,
                                             CoCloseRun.close_kind == pjt_scope(s))).first()
    if run is None or code_name(run.status, session=s) in (None, "미실행"):
        return ""
    return f" {yyyymm}은(는) 결산이 이미 {code_name(run.status, session=s)} 상태입니다. 바뀐 내용은 결산처리를 다시 돌려야 결과에 반영됩니다."


# ------------------------------------------------------------------ 배부방법 (5.9절)

def methods_of(s: Session, acc: int, ym: str, step: int | None = None) -> list[CoAllocMethod]:
    q = select(CoAllocMethod).where(CoAllocMethod.acc_unit_seq == acc, CoAllocMethod.yyyymm == ym, CoAllocMethod.scope == pjt_scope(s))
    if step is not None:
        q = q.where(CoAllocMethod.step_no == step)
    return list(s.scalars(q.order_by(CoAllocMethod.step_no, CoAllocMethod.sort_no, CoAllocMethod.method_seq)))


def get_method(s: Session, acc: int, ym: str, method_seq: int) -> CoAllocMethod:
    m = s.get(CoAllocMethod, method_seq)
    if m is None or m.acc_unit_seq != acc or m.yyyymm != ym or m.scope != pjt_scope(s):
        raise Invalid("이 회계단위·원가연월의 배부방법이 아닙니다. 다시 조회하십시오.")
    return m


def unregistered_centers(s: Session, acc: int, ym: str, step: int) -> list[CoCostCenter]:
    """미등록 코스트센터(5.9절 왼쪽 트리): 그 단계의 보내는 분류(3.7절)에 드는데 그 단계 어느 배부방법에도 보내는 쪽으로 없는 코스트센터."""
    used = {r for (r,) in s.execute(select(CoAllocMethodRow.from_cc_seq).join(CoAllocMethod, CoAllocMethod.method_seq == CoAllocMethodRow.method_seq)
                                    .where(CoAllocMethod.acc_unit_seq == acc, CoAllocMethod.yyyymm == ym, CoAllocMethod.scope == pjt_scope(s),
                                           CoAllocMethod.step_no == step))}
    q = (select(CoCostCenter).where(CoCostCenter.use_yn == True, CoCostCenter.cc_class == code("8001", SENDER_CLASS[step], session=s),  # noqa: E712
                                    or_(CoCostCenter.acc_unit_seq == acc, CoCostCenter.acc_unit_seq.is_(None))).order_by(CoCostCenter.cc_code))
    return [c for c in s.scalars(q) if c.cc_seq not in used]


def tree_rows(s: Session, acc: int, ym: str) -> list[dict]:
    """왼쪽 트리를 계층 순서의 시트 행으로: 단계 → 그 단계의 배부처리명 → 미등록 노드."""
    out: list[dict] = []
    for step in (1, 2):
        out.append({"node_id": f"S{step}", "node_label": STEP_TITLE[step], "node_kind": "단계", "step_no": step, "method_seq": None,
                    "method": None, "depth": 0})
        for m in methods_of(s, acc, ym, step):
            out.append({"node_id": f"M{m.method_seq}", "node_label": m.alloc_name, "node_kind": "배부방법", "step_no": step,
                        "method_seq": m.method_seq, "method": m.method, "depth": 1})
        n = len(unregistered_centers(s, acc, ym, step))
        out.append({"node_id": f"U{step}", "node_label": unreg_title(step), "node_kind": "미등록", "step_no": step, "method_seq": None,
                    "method": None, "depth": 1, "unreg_cnt": n})
    return out


def method_rows(s: Session, m: CoAllocMethod) -> list[CoAllocMethodRow]:
    return list(s.scalars(select(CoAllocMethodRow).where(CoAllocMethodRow.method_seq == m.method_seq).order_by(CoAllocMethodRow.serl)))


def cc_class_name(s: Session, cc_seq: int | None) -> str | None:
    cc = s.get(CoCostCenter, cc_seq) if cc_seq else None
    return code_name(cc.cc_class, session=s) if cc else None


def check_row(s: Session, step: int, method_name: str, row: dict, i: int, block: str, errs: Errors) -> None:
    """명세 한 행의 검사. `block`은 `rows`(자원동인법·직접원가법) 또는 `rates`(지정법)."""
    from_cc = row.get("from_cc_seq")
    cc = s.get(CoCostCenter, from_cc) if from_cc else None
    if cc is None or not cc.use_yn:
        errs.add(block, i, "from_cc_seq", "사용 중인 코스트센터를 고르십시오.")
    elif code_name(cc.cc_class, session=s) != SENDER_CLASS[step]:
        errs.add(block, i, "from_cc_seq", f"{STEP_TITLE[step][:2]} 단계에서 보내는 코스트센터는 {SENDER_CLASS[step]} 분류여야 합니다.")
    if row.get("cost_acct_seq") and s.get(CoCostAcct, row["cost_acct_seq"]) is None:
        errs.add(block, i, "cost_acct_seq", "없는 원가계정입니다.")
    to_cc = row.get("to_cc_seq")
    if to_cc:
        rc = s.get(CoCostCenter, to_cc)
        if rc is None or not rc.use_yn:
            errs.add(block, i, "to_cc_seq", "사용 중인 코스트센터를 고르십시오.")
        elif code_name(rc.cc_class, session=s) not in RECEIVER_CLASSES[step]:
            errs.add(block, i, "to_cc_seq", f"받는 코스트센터는 {'·'.join(RECEIVER_CLASSES[step])} 분류여야 합니다.")
        elif to_cc == from_cc:
            errs.add(block, i, "to_cc_seq", "보내는 코스트센터와 받는 코스트센터가 같습니다.")
    if method_name == "지정법":
        if not to_cc:
            errs.add(block, i, "to_cc_seq", "지정법은 받는 코스트센터가 필요합니다.")
        rate = row.get("rate")
        if rate is None or Decimal(rate) <= 0 or Decimal(rate) > HUNDRED:
            errs.add(block, i, "rate", "비율은 0 초과 100 이하여야 합니다.")
    else:
        scope = code_name(row.get("to_scope"), session=s)
        if scope not in ("분류전체", "지정목록"):
            errs.add(block, i, "to_scope", "받는 대상범위를 고르십시오.")
        elif scope == "지정목록" and not to_cc:
            errs.add(block, i, "to_cc_seq", "받는 대상범위가 지정목록이면 받는 코스트센터를 고르십시오.")
        elif scope == "분류전체" and to_cc:
            errs.add(block, i, "to_cc_seq", "받는 대상범위가 분류전체면 받는 코스트센터를 비우십시오.")
        if method_name == "자원동인법":
            b = row.get("basis_seq")
            if not b:
                errs.add(block, i, "basis_seq", "자원동인법은 배부기준이 필요합니다.")
            else:
                basis = s.get(CoAllocBasis, b)
                if basis is None or not basis.use_pjt:
                    errs.add(block, i, "basis_seq", "프로젝트배부를 쓰는 배부기준을 고르십시오.")


def finalize_method(s: Session, m: CoAllocMethod) -> None:
    """저장 뒤(같은 트랜잭션) 최종 상태 검사 (5.9절 규칙 ①②). 위반이면 `Invalid`로 롤백된다."""
    errs = Errors()
    rows = method_rows(s, m)
    method_name = code_name(m.method, session=s)
    # 방법과 맞지 않는 행(방법을 바꾼 경우)
    for r in rows:
        if method_name == "지정법" and (r.to_cc_seq is None or r.rate is None):
            errs.add("rates", None, None, "배부방법을 지정법으로 바꾸면 명세를 비율 행으로 다시 입력해야 합니다.")
            break
        if method_name != "지정법" and r.to_scope is None:
            errs.add("rows", None, None, "배부방법을 바꾸면 명세를 다시 입력해야 합니다.")
            break
    # ① 지정법 비율 합은 (보내는 코스트센터, 원가계정)마다 100.00000
    if method_name == "지정법":
        sums: dict[tuple, Decimal] = {}
        for r in rows:
            sums[(r.from_cc_seq, r.cost_acct_seq)] = sums.get((r.from_cc_seq, r.cost_acct_seq), Decimal(0)) + Decimal(r.rate or 0)
        for (f, a), total in sums.items():
            if total != HUNDRED:
                cc = s.get(CoCostCenter, f)
                errs.add("rates", None, "rate", f"지정법 비율 합이 100이어야 합니다({cc.cc_name if cc else f}: {format(total.normalize(), 'f')}).")
    # 같은 방법 안에서 (보내는, 원가계정)이 겹치려면 받는 코스트센터가 서로 달라야 한다(지정목록·지정법)
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((r.from_cc_seq, r.cost_acct_seq), []).append(r.to_cc_seq)
    blk = "rates" if method_name == "지정법" else "rows"
    for tos in groups.values():
        if len(tos) > 1 and None in tos:
            errs.add(blk, None, "from_cc_seq", "분류전체 행은 같은 보내는 코스트센터·원가계정에 다른 행과 함께 둘 수 없습니다(한 단계에 한 번만 나옵니다).")
        elif len(set(tos)) != len(tos):
            errs.add(blk, None, "to_cc_seq", "같은 보내는 코스트센터·원가계정이 같은 받는 대상으로 두 번 나옵니다.")
    # ② 같은 단계의 다른 배부방법에도 같은 (보내는, 원가계정)이 나오면 안 된다
    mine = {(r.from_cc_seq, r.cost_acct_seq) for r in rows}
    for other in methods_of(s, m.acc_unit_seq, m.yyyymm, m.step_no):
        if other.method_seq == m.method_seq:
            continue
        for r in method_rows(s, other):
            if (r.from_cc_seq, r.cost_acct_seq) in mine:
                cc = s.get(CoCostCenter, r.from_cc_seq)
                errs.add("rows", None, "from_cc_seq", f"같은 보내는 코스트센터·원가계정은 한 단계에 한 번만 나옵니다"
                                                      f"({cc.cc_name if cc else r.from_cc_seq}은(는) '{other.alloc_name}'에도 있습니다).")
                break
    errs.raise_if_any()


def copy_prev_methods(s: Session, acc: int, ym: str) -> int:
    """[전월데이터복사]: 전월의 프로젝트 배부방법을 명세째 이 달로 복사한다. 이 달에 이미 있으면 막는다."""
    from .master_services import prev_ym

    assert_method_open(s, acc, ym)
    if methods_of(s, acc, ym):
        raise Conflict(f"{ym}에 이미 배부방법이 있어 전월 데이터를 가져올 수 없습니다. 먼저 지우십시오.")
    prev = methods_of(s, acc, prev_ym(ym))
    if not prev:
        raise Invalid(f"{prev_ym(ym)}에 등록한 배부방법이 없습니다.")
    for pm in prev:
        nm = CoAllocMethod(acc_unit_seq=acc, yyyymm=ym, scope=pm.scope, step_no=pm.step_no, alloc_name=pm.alloc_name, method=pm.method,
                           sort_no=pm.sort_no)
        s.add(nm)
        s.flush()
        for r in method_rows(s, pm):
            s.add(CoAllocMethodRow(method_seq=nm.method_seq, serl=r.serl, from_cc_seq=r.from_cc_seq, cost_acct_seq=r.cost_acct_seq,
                                   basis_seq=r.basis_seq, to_scope=r.to_scope, to_cc_seq=r.to_cc_seq, rate=r.rate))
    s.flush()
    return len(prev)


def move_method(s: Session, m: CoAllocMethod, delta: int) -> bool:
    """↑ ↓: 같은 단계 안에서 한 칸 옮긴다. 옮겼으면 True, 끝이라 못 옮겼으면 False. 순서 번호는 1부터 다시 매긴다."""
    assert_method_open(s, m.acc_unit_seq, m.yyyymm)
    sibs = methods_of(s, m.acc_unit_seq, m.yyyymm, m.step_no)
    idx = next(i for i, x in enumerate(sibs) if x.method_seq == m.method_seq)
    j = idx + delta
    if j < 0 or j >= len(sibs):
        return False
    sibs[idx], sibs[j] = sibs[j], sibs[idx]
    for n, x in enumerate(sibs, start=1):
        if x.sort_no != n:
            x.sort_no = n
    s.flush()
    return True


# ------------------------------------------------------------------ 호기배부기준 (5.12절, 7.6절)

ELEM_ALL = "전체"
ELEMS = ("재료비", "노무비", "경비")


def project_acc_unit(s: Session, p: PjProject) -> int | None:
    bu = s.get(DaBizUnit, p.biz_unit_seq) if p.biz_unit_seq else None
    return bu.acc_unit_seq if bu else None


def assert_unit_basis_open(s: Session, p: PjProject, apply_from: str) -> None:
    """5.12절 규칙 ⑤·7.11절: 마감된 달 이전(마감된 달 포함)의 적용시작연월로는 등록·수정·삭제할 수 없다."""
    closed = last_closed_ym(s, project_acc_unit(s, p))
    if closed and apply_from <= closed:
        raise Conflict(f"{closed}까지 프로젝트 제조원가마감이 되어 있어 적용시작연월 {apply_from}의 호기배부기준을 입력·수정·삭제할 수 없습니다.")


def unit_basis_docs(s: Session, pjt_seq: int) -> list[tuple[str, str, str]]:
    """프로젝트의 등록 목록 (적용시작연월, 원가요소 코드, 배부기준 코드). 적용시작연월 내림차순."""
    q = (select(CoUnitAllocBasis.apply_from, CoUnitAllocBasis.cost_elem, CoUnitAllocBasis.basis_kind).where(CoUnitAllocBasis.pjt_seq == pjt_seq)
         .distinct().order_by(CoUnitAllocBasis.apply_from.desc(), CoUnitAllocBasis.cost_elem))
    return [(a, e, b) for a, e, b in s.execute(q)]


def unit_basis_rows(s: Session, pjt_seq: int, apply_from: str, cost_elem: str) -> list[CoUnitAllocBasis]:
    return list(s.scalars(select(CoUnitAllocBasis).where(CoUnitAllocBasis.pjt_seq == pjt_seq, CoUnitAllocBasis.apply_from == apply_from,
                                                         CoUnitAllocBasis.cost_elem == cost_elem).order_by(CoUnitAllocBasis.unit_seq)))


def default_unit_basis(s: Session, company_seq: int) -> str:
    """5.12절 규칙 ①: 등록이 없으면 환경설정 자체 2(`UNIT_ALLOC_DEFAULT`)의 기준."""
    row = get_env(s, company_seq, "UNIT_ALLOC_DEFAULT")
    return (row.env_value if row and row.env_value else "계약금액비율")


def effective_unit_basis(s: Session, company_seq: int, pjt_seq: int, yyyymm: str, cost_elem: str) -> dict:
    """원가요소 하나에 그 달 쓸 호기배부기준 (5.12절 규칙 ①~③). 결산의 호기 배부(7.6절)가 부르는 읽기 함수다.

    - 그 원가요소 이름으로 등록한 것 가운데 적용시작연월이 `yyyymm` 이하로 가장 늦은 것(규칙 ③). 없으면 "전체"로 등록한 것에서 같은 방식으로 찾는다
      (규칙 ②: 개별이 앞선다). 그래도 없으면 환경설정 기본(규칙 ①).
    - 반환: `{"basis_kind": 이름, "apply_from": 연월|None, "source": "개별"|"전체"|"기본", "rates": {unit_seq: Decimal}}`
      (`rates`는 지정비율일 때만 값이 있다).
    """
    docs = unit_basis_docs(s, pjt_seq)
    for want, source in ((cost_elem, "개별"), (ELEM_ALL, "전체")):
        cands = [d for d in docs if code_name(d[1], session=s) == want and d[0] <= yyyymm]
        if cands:
            apply_from, elem, basis_cd = cands[0]
            kind = code_name(basis_cd, session=s)
            rates = {r.unit_seq: Decimal(r.rate or 0) for r in unit_basis_rows(s, pjt_seq, apply_from, elem)} if kind == "지정비율" else {}
            return {"basis_kind": kind, "apply_from": apply_from, "source": source, "rates": rates}
    return {"basis_kind": default_unit_basis(s, company_seq), "apply_from": None, "source": "기본", "rates": {}}


def basis_text(s: Session, company_seq: int, pjt_seq: int, yyyymm: str) -> str:
    """왼쪽 시트 `적용 기준`: 전체와 원가요소별로 그 달 쓰는 기준을 한 줄로. 등록이 없으면 `기본(…)`."""
    docs = unit_basis_docs(s, pjt_seq)
    if not any(d[0] <= yyyymm for d in docs):
        return f"기본({default_unit_basis(s, company_seq)})"
    parts = []
    whole = effective_unit_basis(s, company_seq, pjt_seq, yyyymm, ELEM_ALL)
    if whole["source"] != "기본":
        parts.append(f"전체: {whole['basis_kind']}")
    for e in ELEMS:
        r = effective_unit_basis(s, company_seq, pjt_seq, yyyymm, e)
        if r["source"] == "개별":
            parts.append(f"{e}: {r['basis_kind']}")
    return ", ".join(parts) if parts else f"기본({default_unit_basis(s, company_seq)})"


def unit_contract_amounts(s: Session, p: PjProject) -> dict[int, int]:
    """호기별 계약금액(원화): 현재 차수 계약품목의 호기 행."""
    out: dict[int, int] = {}
    for c in s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == p.pjt_seq, PjContractItem.rev == p.rev,
                                                    PjContractItem.unit_seq.is_not(None))):
        out[c.unit_seq] = out.get(c.unit_seq, 0) + int(c.krw_amt or 0)
    return out


def project_units(s: Session, pjt_seq: int) -> list[PjUnit]:
    return list(s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq).order_by(PjUnit.unit_order)))
