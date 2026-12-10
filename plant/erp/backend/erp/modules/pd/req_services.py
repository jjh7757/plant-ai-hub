"""생산의뢰 처리 도우미 (ERP 04 5.3.1절, 7.1·7.2절).

생산의뢰입력 화면, 주간생산계획입력의 생산계획가져오기, 02 재료자원조회(멀티)의 Jump(`init_from_bom`)가 같이 쓴다.
다른 모듈 처리(`pj.services`)는 서명 그대로 부르고, 이 모듈의 테이블은 여기서만 고친다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, NotFound
from plant_common.web.principal import Principal

from ...lookups import fill_help
from ..pj import services as pj
from ..pj.models import PjBom, PjUnit, PjWbs
from .models import PdPlan, PdReqRow

FROM_BOM = "PJBOM"


# ---------------------------------------------------------------- 진행수량 (7.2절)

def bom_progress_sum(s: Session, pjt_seq: int, serl: int) -> Decimal:
    """02가 재료자원 행의 진행수량을 세는 방식과 같다: 등록된 조회 처리(03 구매·외주 요청, 04 생산의뢰)의 합."""
    return sum((Decimal(fn(s, pjt_seq, serl) or 0) for fn in pj.BOM_PROGRESS_SOURCES), Decimal(0))


def bom_remaining(s: Session, bom: PjBom) -> Decimal:
    """재료자원 잔량 = 총소요량 − 진행수량(5.3.1절 규칙, 02 S34)."""
    return max(Decimal(bom.total_qty or 0) - bom_progress_sum(s, bom.pjt_seq, bom.serl), Decimal(0))


def bom_key(r: PdReqRow) -> tuple[int, int] | None:
    return (r.from_seq, r.from_serl) if r.from_kind == FROM_BOM and r.from_seq and r.from_serl else None


def refresh_bom_keys(s: Session, keys: set[tuple[int, int]]) -> None:
    """원천이 재료자원인 의뢰 행의 (`pjt_seq`, 재료자원 행)마다 02의 진행수량 갱신 처리를 부른다(7.2절). 지워진 재료자원 행은 건너뛴다."""
    s.flush()
    for pjt_seq, serl in sorted(keys):
        try:
            pj.refresh_bom_progress(s, pjt_seq, serl)
        except NotFound:
            continue


def progress_of(s: Session, req_qty, plan_qty, *, stopped: bool) -> str:
    """진행상태(7.2절): 사용자가 중단 → `중단`, 계획수량 = 0 → `작성`, 계획수량 ≥ 의뢰수량 → `완료`. 그 사이(일부 반영)는 `작성`이다(4.4절)."""
    if stopped:
        return code("6016", "중단", session=s)
    return code("6016", "완료" if Decimal(plan_qty or 0) >= Decimal(req_qty or 0) and Decimal(req_qty or 0) > 0 else "작성", session=s)


def planned_qty(s: Session, req_seq: int, serl: int) -> Decimal:
    """그 의뢰 행을 원천으로 한 생산계획의 계획수량 합(`pd_req_row.plan_qty`는 이 값이다)."""
    return Decimal(s.scalar(select(func.coalesce(func.sum(PdPlan.plan_qty), 0)).where(
        PdPlan.req_seq == req_seq, PdPlan.req_serl == serl)) or 0)


def has_plan(s: Session, req_seq: int, serl: int) -> bool:
    return s.scalars(select(PdPlan.plan_seq).where(PdPlan.req_seq == req_seq, PdPlan.req_serl == serl).limit(1)).first() is not None


def sync_plan_qty(s: Session, keys: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """의뢰 행의 계획수량·진행상태를 생산계획에서 다시 센다(계획 저장·삭제와 같은 트랜잭션). 02 갱신이 필요한 재료자원 키를 돌려준다."""
    s.flush()
    boms: set[tuple[int, int]] = set()
    stopped = code("6016", "중단", session=s)
    for req_seq, serl in keys:
        r = s.get(PdReqRow, (req_seq, serl))
        if r is None:
            continue
        r.plan_qty = planned_qty(s, req_seq, serl)
        r.progress = progress_of(s, r.req_qty, r.plan_qty, stopped=r.progress == stopped)
        if (k := bom_key(r)):
            boms.add(k)
    return boms


# ---------------------------------------------------------------- 프로젝트 데이터 권한 (7.1절)

def project_visible(s: Session, user: Principal, col):
    """조회에서 권한 없는 프로젝트의 행을 빼는 조건. 프로젝트가 없는 행은 보인다. 모든 프로젝트를 볼 수 있으면 `None`."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    return or_(col.is_(None), col.in_(ok or [-1]))


# ---------------------------------------------------------------- 표시 칸 채우기

def fill_project_cols(s: Session, rows: list[dict]) -> list[dict]:
    """프로젝트·호기·WBS 표시 칸. 호기의 번호·이름은 `unit_cd`(단위 칸 이름)와 겹치지 않게 `pj_unit_no`·`unit_nm`에 둔다."""
    fill_help(s, rows, "pjt_seq", "pjt")
    units = {u.unit_seq: u for u in s.scalars(select(PjUnit).where(PjUnit.unit_seq.in_({r.get("unit_seq") for r in rows} - {None})))}
    wbs_keys = {r.get("wbs_key") for r in rows} - {None}
    wbs = ({(w.pjt_seq, w.wbs_key): w for w in s.scalars(select(PjWbs).where(PjWbs.wbs_key.in_(wbs_keys)))} if wbs_keys else {})
    for r in rows:
        u = units.get(r.get("unit_seq"))
        r["pj_unit_no"] = u.unit_no if u else None
        r["unit_nm"] = u.unit_name if u else None
        w = wbs.get((r.get("pjt_seq"), r.get("wbs_key")))
        r["wbs_no"] = w.wbs_order if w else None
        r["wbs_name"] = w.wbs_name if w else None
    return rows


def fill_req_rows(s: Session, rows: list[dict]) -> list[dict]:
    """생산의뢰 명세 행의 프로젝트·호기·WBS·품목·단위 표시 칸."""
    from ..da.models import DaItem, DaUnit

    fill_project_cols(s, rows)
    fill_help(s, rows, "item_seq", "item")
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.get("item_seq") for r in rows} - {None})))}
    units = {u.unit_seq: u for u in s.scalars(select(DaUnit).where(DaUnit.unit_seq.in_({r.get("unit_cd") for r in rows} - {None})))}
    for r in rows:
        it = items.get(r.get("item_seq"))
        r["spec"] = it.spec if it else None
        u = units.get(r.get("unit_cd"))
        r["unit_cd_cd"] = u.unit_cd if u else None
        r["unit_cd_nm"] = u.unit_name if u else None
    return rows


def item_base_unit(s: Session, item_seq: int) -> int | None:
    from ..da.models import DaItem

    it = s.get(DaItem, item_seq)
    return it.base_unit_seq if it else None


# ---------------------------------------------------------------- 재료자원 Jump의 받는 쪽 (5.3.1절 규칙)

def init_from_bom(s: Session, user: Principal, pjt_seq: int, bom_serls: list[int]) -> dict:
    """02 프로젝트재료자원조회(멀티)의 Jump가 `생산의뢰입력`을 여는 `init` 값(5.3.1절 규칙, `NEEDS.md` 1절 8번).

    조달구분이 `사내제작`인 재료자원 행만 받는다. 행마다 프로젝트·호기·품목·단위(품목의 기준단위)·의뢰수량(02의 잔량 =
    총소요량 − 진행수량)·완료요청일(재료자원의 입고요청일)·BOM레벨이 채워지고 원천은 `from_kind = 'PJBOM'`, `from_seq = pjt_seq`,
    `from_serl = 재료자원 행`이다. 확인필요가 켜졌거나 삭제 표시된 행, 잔량이 없는 행은 넘기지 않는다. 프로젝트는 `확정`
    프로젝트만, 프로젝트 데이터 권한이 있어야 한다(7.1절).

    반환: `{"head": {...}, "sheets": {"items": [행(_state A)]}}`. 저장은 입력 화면이 한다.
    """
    p = pj.validate_project_ref(s, pjt_seq, user=user, new_input=True)
    inhouse = code("7010", "사내제작", session=s)
    rows: list[dict] = []
    for serl in bom_serls:
        bom = s.get(PjBom, (pjt_seq, serl))
        if bom is None:
            raise NotFound(f"재료자원 행 {serl}이(가) 없습니다.")
        if bom.proc_cd != inhouse:
            raise Conflict(f"재료자원 행 {bom.bom_level}은(는) 조달구분이 사내제작이 아니라 생산의뢰로 넘길 수 없습니다.")
        if bom.del_yn:
            raise Conflict(f"재료자원 행 {bom.bom_level}은(는) 삭제 표시되어 생산의뢰로 넘길 수 없습니다.")
        if bom.check_yn:
            raise Conflict(f"재료자원 행 {bom.bom_level}은(는) 확인필요가 켜져 있어 생산의뢰로 넘길 수 없습니다.")
        if not bom.item_seq:
            raise Conflict(f"재료자원 행 {bom.bom_level}에 품목이 없습니다.")
        remain = bom_remaining(s, bom)
        if remain <= 0:
            raise Conflict(f"재료자원 행 {bom.bom_level}은(는) 의뢰할 잔량이 없습니다.")
        rows.append({"_state": "A", "pjt_seq": pjt_seq, "unit_seq": bom.unit_seq, "item_seq": bom.item_seq,
                     "unit_cd": item_base_unit(s, bom.item_seq) or bom.pur_unit_seq, "req_qty": remain,
                     "due_date": bom.in_req_date, "plan_qty": Decimal(0), "progress": code("6016", "작성", session=s),
                     "bom_level": bom.bom_level, "from_kind": FROM_BOM, "from_seq": pjt_seq, "from_serl": serl})
    head = {"biz_unit_seq": p.biz_unit_seq or user.biz_unit_seq, "req_date": clock.today(), "req_dept_seq": user.dept_seq,
            "req_emp_seq": user.emp_seq}
    fill_help(s, [head], "biz_unit_seq", "biz_unit")
    fill_help(s, [head], "req_dept_seq", "dept")
    fill_help(s, [head], "req_emp_seq", "emp")
    return {"head": head, "sheets": {"items": fill_req_rows(s, rows)}}


def forbid_project(s: Session, user: Principal, pjt_seq: int | None, msg: str = "권한이 없는 프로젝트의 행입니다.") -> None:
    """프로젝트 데이터 권한이 없으면 `Forbidden`. 프로젝트가 없는 행은 통과한다(7.1절). 03 `pu.req_services.forbid_project`와 같은 꼴."""
    if pjt_seq and not pj.has_project_access(s, int(pjt_seq), user):
        raise Forbidden(msg)


def assert_doc_access(s: Session, user: Principal, row_model, doc_col: str, doc_seq: int,
                      msg: str = "권한이 없는 프로젝트의 행이 있는 문서입니다.") -> None:
    """문서의 행 전부 중 권한 없는 프로젝트의 행이 하나라도 있으면 `Forbidden`(머리 조회·문서 삭제·머리 저장, 7.1절)."""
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
