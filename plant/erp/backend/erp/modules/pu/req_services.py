"""구매요청 처리 도우미 (ERP 03 5.3·5.4절, 7.1·7.2·7.4·7.10절).

프로젝트구매요청입력·프로젝트구매요청품목조회 화면과 02 재료자원조회(멀티)의 Jump가 같이 쓴다.
다른 모듈 처리(`pj.services`)는 서명 그대로 부르고, 이 모듈의 테이블은 여기서만 고친다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, NotFound
from plant_common.web.principal import Principal

from ...lookups import fill_help
from ..pj import services as pj
from ..pj.models import PjBom, PjWbs
from .models import PuApproRow, PuReqRow

DOC_PJT = "PJT"  # 프로젝트 화면에서 작성한 문서(1.4절)
FROM_BOM = "PJBOM"


# ---------------------------------------------------------------- 진행수량·진행상태 (7.1절)


def recalc_req_row(s: Session, r: PuReqRow) -> None:
    """품의진행수량이 요청수량에 닿으면 `완료`, 아니면 `작성`(7.1절). 중단은 `is_stopped`가 따로 가진다."""
    r.progress = code("5005", "완료" if (r.appro_qty or 0) >= (r.req_qty or 0) else "작성", session=s)


def refresh_bom_keys(s: Session, keys: set[tuple[int, int]]) -> None:
    """원천이 재료자원인 요청 행의 (`pjt_seq`, 재료자원 행)마다 02의 진행수량 갱신 처리를 부른다(7.1절). 지워진 재료자원 행은 건너뛴다."""
    s.flush()
    for pjt_seq, serl in sorted(keys):
        try:
            pj.refresh_bom_progress(s, pjt_seq, serl)
        except NotFound:
            continue


def bom_key(r: PuReqRow) -> tuple[int, int] | None:
    return (r.from_seq, r.from_serl) if r.from_kind == FROM_BOM and r.from_seq and r.from_serl else None


def sync_req_appro_qty(s: Session, keys: set[tuple[int, int]]) -> None:
    """품의 저장·삭제와 같은 트랜잭션에서 요청 행의 품의진행수량을 다시 합산하고 진행상태를 맞춘다(7.1절).
    중단된 요청 행은 미품의 잔량이 재료자원 잔량으로 돌아가는 값이 바뀌므로 02 갱신도 함께 부른다."""
    s.flush()
    boms: set[tuple[int, int]] = set()
    for req_seq, serl in keys:
        r = s.get(PuReqRow, (req_seq, serl))
        if r is None:
            continue
        r.appro_qty = s.scalar(select(func.coalesce(func.sum(PuApproRow.appro_qty), 0)).where(
            PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == req_seq, PuApproRow.from_serl == serl)) or Decimal(0)
        recalc_req_row(s, r)
        if r.is_stopped and (k := bom_key(r)):
            boms.add(k)
    refresh_bom_keys(s, boms)


# ---------------------------------------------------------------- 프로젝트 데이터 권한 (8.1절)


def project_visible(s: Session, user: Principal, col):
    """조회에서 권한 없는 프로젝트의 행을 빼는 조건. 프로젝트가 없는 행은 보인다. 모든 프로젝트를 볼 수 있으면 `None`."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    return or_(col.is_(None), col.in_(ok or [-1]))


def forbid_project(s: Session, user: Principal, pjt_seq: int | None, msg: str = "권한이 없는 프로젝트의 행입니다.") -> None:
    """프로젝트 데이터 권한이 없으면 `Forbidden`. 프로젝트가 없는 행은 통과한다(8.1절)."""
    if pjt_seq and not pj.has_project_access(s, int(pjt_seq), user):
        raise Forbidden(msg)


def assert_doc_access(s: Session, user: Principal, row_model, doc_col: str, doc_seq: int,
                      msg: str = "권한이 없는 프로젝트의 행이 있는 문서입니다.") -> None:
    """문서의 행 전부 중 권한 없는 프로젝트의 행이 하나라도 있으면 `Forbidden`(머리 조회·문서 삭제·일괄 처리, 8.1절)."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return
    pcol = row_model.pjt_seq
    n = s.scalar(select(func.count()).select_from(row_model).where(
        getattr(row_model, doc_col) == doc_seq, pcol.is_not(None), pcol.not_in(ok or [-1])))
    if n:
        raise Forbidden(msg)


def doc_visible(s: Session, user: Principal, head_model, doc_col: str, row_model):
    """키 없는 조회(가장 최근 문서)가 권한 없는 프로젝트의 행이 든 문서를 고르지 않게 하는 조건. 모두 볼 수 있으면 `None`."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    pcol = row_model.pjt_seq
    return ~exists().where(getattr(row_model, doc_col) == getattr(head_model, doc_col), pcol.is_not(None), pcol.not_in(ok or [-1]))


# ---------------------------------------------------------------- 표시 칸 채우기


def fill_item_rows(s: Session, rows: list[dict], *, unit_field: str = "unit_code") -> list[dict]:
    """명세 행의 프로젝트·호기·품목·단위·창고·거래처·예산과목 표시 칸(`…_cd`·`…_nm`)과 규격·WBS명을 채운다."""
    from ..da.models import DaItem

    fill_help(s, rows, "pjt_seq", "pjt")
    fill_help(s, rows, "unit_seq", "pj_unit")
    fill_help(s, rows, "item_seq", "item")
    fill_help(s, rows, unit_field, "unit")
    fill_help(s, rows, "wh_seq", "pu_wh")
    fill_help(s, rows, "cust_seq", "cust")
    fill_help(s, rows, "budget_acct_seq", "pj_budget_acct")
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.get("item_seq") for r in rows} - {None})))}
    wbs = {(w.pjt_seq, w.wbs_key): w.wbs_name for w in s.scalars(
        select(PjWbs).where(PjWbs.wbs_key.in_({r.get("wbs_key") for r in rows} - {None})))} if any(r.get("wbs_key") for r in rows) else {}
    for r in rows:
        it = items.get(r.get("item_seq"))
        r["spec"] = it.spec if it else None
        r["wbs_name"] = wbs.get((r.get("pjt_seq"), r.get("wbs_key")))
    return rows


# ---------------------------------------------------------------- 재료자원 Jump의 받는 쪽 (5.3절, 7.1절)


def bom_remaining(s: Session, bom: PjBom) -> Decimal:
    """02가 계산하는 요청 잔량 = 총소요량 − 진행수량. 진행수량은 이 모듈의 조회 처리(`bom_progress_total`)로 지금 센 값이다."""
    from .services import bom_progress_total

    return max(Decimal(bom.total_qty or 0) - bom_progress_total(s, bom.pjt_seq, bom.serl), Decimal(0))


def init_from_bom(s: Session, user: Principal, pjt_seq: int, bom_serls: list[int]) -> dict:
    """02 프로젝트재료자원조회(멀티)의 Jump가 `프로젝트구매요청입력`을 여는 `init` 값(5.3절 규칙 1·2).

    구매요청구분은 `프로젝트재료자원`, 행마다 프로젝트·호기·품목·단위·요청수량(02의 잔량)·예산과목이 채워지고 원천은
    `from_kind = 'PJBOM'`, `from_seq = pjt_seq`, `from_serl = 재료자원 행`이다. 확인필요가 켜진 행은 넘기지 않는다(02 몫이나
    여기서도 막는다). 프로젝트는 `확정` 프로젝트만, 프로젝트 데이터 권한이 있어야 한다(1.6절).
    반환: `{"head": {...}, "sheets": {"items": [행(_state A)]}}`. 저장은 입력 화면이 한다.
    """
    p = pj.validate_project_ref(s, pjt_seq, user=user, new_input=True)
    rows: list[dict] = []
    for serl in bom_serls:
        bom = s.get(PjBom, (pjt_seq, serl))
        if bom is None:
            raise NotFound(f"재료자원 행 {serl}이(가) 없습니다.")
        if bom.check_yn:
            raise Conflict(f"재료자원 행 {bom.bom_level}은(는) 확인필요가 켜져 있어 구매요청으로 넘길 수 없습니다.")
        if not bom.item_seq:
            raise Conflict(f"재료자원 행 {bom.bom_level}에 품목이 없습니다.")
        remain = bom_remaining(s, bom)
        if remain <= 0:
            raise Conflict(f"재료자원 행 {bom.bom_level}은(는) 요청할 잔량이 없습니다.")
        rows.append({"_state": "A", "pjt_seq": pjt_seq, "unit_seq": bom.unit_seq, "item_seq": bom.item_seq,
                     "unit_code": bom.pur_unit_seq or _item_unit(s, bom.item_seq), "req_qty": remain,
                     "due_req_date": bom.in_req_date, "in_out_kind": code("5003", "내수", session=s),
                     "budget_acct_seq": bom.budget_acct_seq, "from_kind": FROM_BOM, "from_seq": pjt_seq,
                     "from_serl": serl})
    head = {"biz_unit_seq": p.biz_unit_seq or user.biz_unit_seq, "req_date": clock.today(), "dept_seq": user.dept_seq,
            "emp_seq": user.emp_seq, "req_kind": code("5001", "프로젝트재료자원", session=s)}
    fill_help(s, [head], "dept_seq", "dept")
    fill_help(s, [head], "emp_seq", "emp")
    return {"head": head, "sheets": {"items": fill_item_rows(s, rows)}}


def _item_unit(s: Session, item_seq: int) -> int | None:
    from ..da.models import DaItem

    it = s.get(DaItem, item_seq)
    return (it.purchase_unit_seq or it.base_unit_seq) if it else None


def today() -> date:
    return clock.today()
