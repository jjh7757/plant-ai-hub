"""프로젝트구매발주일괄생성·프로젝트구매발주삭제 (ERP 03 5.6절 버튼, 7.1·7.2·7.3절).

프로젝트구매품의품목조회의 두 버튼이 쓴다. 발주 화면(프로젝트구매발주입력, 다음 묶음)과 같은 테이블·계산을 쓰되 이 파일은
"품의 행 → 발주"를 일괄로 만들고 지우는 일만 한다.

- 일괄생성: 고른 품의 행(확정된 품의의 미완료 행, 중단 아님)을 구매거래처·내외자구분·통화별로 묶어 발주 한 건씩 만든다. 발주일은 오늘,
  납품예정일(최초 포함)은 요청납기일, 발주수량은 미발주수량, 만든 발주는 `is_bulk = 1`이다.
  발주 머리의 환율은 묶음의 첫 행 값이다(묶음 기준에 환율이 없다[자체]). 발주부서·담당자는 만든 사람의 것(사원이 연결되지 않은 관리자는 품의의 것).
- 일괄삭제: 일괄 생성된 발주만 지운다. 납품·입고가 진행된 발주, 납기 변경 이력이 있는 발주는 지우지 않는다. 지우면 품의 행의 발주수량을 되돌린다.
- 품의 행의 발주수량·진행상태는 발주 행에서 다시 합산한다(7.1절, `sync_appro_po_qty`).
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, NotFound
from plant_common.numbering import next_no
from plant_common.web.principal import Principal

from ..pj import services as pj
from . import doc_common as dc
from .models import PuAppro, PuApproRow, PuPo, PuPoDueHist, PuPoRow

NOT_SAME = "구매거래처·내외자구분·통화가 같은 행끼리만 한 발주로 넘길 수 있습니다."


def sync_appro_po_qty(s: Session, keys: set[tuple[int, int]]) -> None:
    """품의 행의 발주수량을 발주 행(`from_kind = 'PUAPPRO'`)의 발주수량 합으로 다시 넣고 진행상태를 맞춘다(7.1절 "발주수량 ≥ 품의수량 → 완료")."""
    s.flush()
    for appro_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        r = s.get(PuApproRow, (appro_seq, serl))
        if r is None:
            continue
        r.po_qty = Decimal(s.scalar(select(func.coalesce(func.sum(PuPoRow.po_qty), 0)).where(
            PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == appro_seq, PuPoRow.from_serl == serl)) or 0)
        r.progress = code("5006", "완료" if r.po_qty >= r.appro_qty else "미완료", session=s)
    s.flush()


def open_po_qty(r: PuApproRow) -> Decimal:
    """미발주수량 = 품의수량 − 발주수량."""
    return max(Decimal(r.appro_qty or 0) - Decimal(r.po_qty or 0), Decimal(0))


def check_appro_row(a: PuAppro, r: PuApproRow) -> None:
    """발주로 넘길 수 있는 품의 행인가(5.6절 "확정된 품의의 미완료 행"). 아니면 `Conflict`."""
    label = f"{a.appro_no}-{r.serl}"
    if not a.is_confirmed:
        raise Conflict(f"{label}: 확정된 품의의 행만 발주로 넘길 수 있습니다(결재가 끝나야 확정됩니다).")
    if r.is_stopped:
        raise Conflict(f"{label}: 중단된 행은 발주로 넘길 수 없습니다.")
    if open_po_qty(r) <= 0:
        raise Conflict(f"{label}: 발주할 잔량이 없습니다(이미 발주가 끝난 행입니다).")


def load_rows(s: Session, user: Principal, keys: list[tuple[int, int]]) -> list[tuple[PuAppro, PuApproRow]]:
    """고른 품의 행을 읽고 검사한다(확정·미완료·같은 거래처·내외자구분·통화, 프로젝트 권한). 키 순서를 지킨다."""
    if not keys:
        raise Conflict("발주로 넘길 품의 행을 고르십시오.")
    out: list[tuple[PuAppro, PuApproRow]] = []
    for appro_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        r = s.get(PuApproRow, (appro_seq, serl))
        a = s.get(PuAppro, appro_seq)
        if r is None or a is None:
            raise NotFound("구매품의 행이 없습니다. 다시 조회하십시오.")
        check_appro_row(a, r)
        if r.pjt_seq:
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, new_input=False)
        out.append((a, r))
    return out


def group_key(r: PuApproRow) -> tuple:
    return (r.cust_seq, r.in_out_kind, r.cur_code)


def create_bulk_po(s: Session, user: Principal, keys: list[tuple[int, int]]) -> list[PuPo]:
    """선택한 품의 행을 구매거래처·내외자구분·통화별로 묶어 발주를 만든다. 만든 발주 머리 목록을 돌려준다."""
    pairs = load_rows(s, user, keys)
    today = clock.today()
    mode = dc.krw_mode(s)
    groups: dict[tuple, list[tuple[PuAppro, PuApproRow]]] = defaultdict(list)
    for a, r in pairs:
        groups[group_key(r)].append((a, r))
    made: list[PuPo] = []
    touched: set[tuple[int, int]] = set()
    for (cust_seq, in_out_kind, cur_code), members in groups.items():
        first_a, first_r = members[0]
        po = PuPo(po_no="", doc_kind="PJT", po_date=today, biz_unit_seq=first_a.biz_unit_seq,
                  dept_seq=user.dept_seq or first_a.dept_seq, emp_seq=user.emp_seq or first_a.emp_seq,
                  in_out_kind=in_out_kind, cust_seq=cust_seq, cur_code=cur_code, ex_rate=first_r.ex_rate or Decimal(1),
                  amd_rev=0, is_bulk=True, supply_qty=Decimal(0))
        no = next_no("PU_PO", today, session=s)
        if no is None:
            raise Conflict("발주번호 자동 채번이 꺼져 있어 일괄 생성할 수 없습니다. 발주를 한 건씩 입력하십시오.")
        po.po_no = no
        s.add(po)
        s.flush()
        rows = []
        for n, (a, r) in enumerate(members, start=1):
            qty = open_po_qty(r)
            calc = dc.calc_row(qty=qty, price=r.price, ex_rate=po.ex_rate, vat_rate=r.vat_rate, is_vat_incl=bool(r.is_vat_incl), mode=mode)
            row = PuPoRow(po_seq=po.po_seq, serl=n, pjt_seq=r.pjt_seq, unit_seq=r.unit_seq, wbs_key=r.wbs_key, item_seq=r.item_seq,
                          unit_code=r.pu_unit, maker=r.maker, due_date=r.due_req_date, orig_due_date=r.due_req_date, po_qty=qty,
                          price=r.price, is_vat_incl=bool(r.is_vat_incl), vat_rate=r.vat_rate, wh_seq=r.wh_seq,
                          budget_acct_seq=r.budget_acct_seq, delv_qty=Decimal(0), in_qty=Decimal(0),
                          delv_progress=code("5006", "미완료", session=s),
                          in_progress=code("5006", "미완료", session=s),
                          from_kind="PUAPPRO", from_seq=a.appro_seq, from_serl=r.serl, **calc)
            s.add(row)
            rows.append(row)
            touched.add((a.appro_seq, r.serl))
        s.flush()
        for k, v in dc.head_sums(rows).items():
            setattr(po, k, v)
        po.supply_qty = sum((x.po_qty for x in rows), Decimal(0))
        made.append(po)
    sync_appro_po_qty(s, touched)
    check_appro_totals(s, touched)
    return made


def check_appro_totals(s: Session, keys: set[tuple[int, int]]) -> None:
    """품의 행별 발주수량 합이 품의수량을 넘지 않는가(7.2절 "수량은 원천 잔량을 넘을 수 없다"). 일반 발주입력의 `_check_appro_totals`와 같은 검사."""
    for appro_seq, serl in sorted(keys):
        ar = s.get(PuApproRow, (appro_seq, serl))
        if ar is None:
            continue
        total = Decimal(s.scalar(select(func.coalesce(func.sum(PuPoRow.po_qty), 0)).where(
            PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == appro_seq, PuPoRow.from_serl == serl)) or 0)
        if total > Decimal(ar.appro_qty):
            raise Conflict(f"품의 행의 미발주수량을 넘는 발주입니다(품의수량 {dc.fmt_dec(ar.appro_qty)}, 발주 합계 {dc.fmt_dec(total)}).")


def delete_bulk_po(s: Session, keys: list[tuple[int, int]], user: Principal | None = None) -> list[str]:
    """고른 품의 행에서 일괄 생성된 발주를 지운다. 지운 발주번호 목록을 돌려준다.

    일괄 생성이 아닌 발주(발주입력에서 만든 것)·납품이 진행된 발주·납기 변경 이력이 있는 발주는 `Conflict`로 막는다(5.6절)."""
    if not keys:
        raise Conflict("지울 발주의 품의 행을 고르십시오.")
    po_seqs: set[int] = set()
    for appro_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        for pr in s.scalars(select(PuPoRow).where(PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == appro_seq,
                                                  PuPoRow.from_serl == serl)):
            po_seqs.add(pr.po_seq)
    if not po_seqs:
        raise Conflict("고른 품의 행에서 만든 발주가 없습니다.")
    removed: list[str] = []
    touched: set[tuple[int, int]] = set()
    for po_seq in sorted(po_seqs):
        po = s.get(PuPo, po_seq)
        rows = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po_seq)))
        if user is not None:  # 지우는 발주의 행 전부에 프로젝트 데이터 권한(8.1절)
            for x in rows:
                if x.pjt_seq and not pj.has_project_access(s, x.pjt_seq, user):
                    raise Forbidden(f"발주 {po.po_no}에 권한이 없는 프로젝트의 행이 있어 지울 수 없습니다.")
        if not po.is_bulk:
            raise Conflict(f"발주 {po.po_no}은(는) 일괄 생성된 발주가 아니라 여기서 지울 수 없습니다. 구매발주입력에서 지우십시오.")
        if any((x.delv_qty or 0) > 0 or (x.in_qty or 0) > 0 for x in rows):
            raise Conflict(f"발주 {po.po_no}은(는) 납품이 진행되어 지울 수 없습니다.")
        if s.scalars(select(PuPoDueHist.hist_seq).where(PuPoDueHist.po_seq == po_seq).limit(1)).first():
            raise Conflict(f"발주 {po.po_no}은(는) 납기 변경 이력이 있어 지울 수 없습니다.")
        for x in rows:
            if x.from_kind == "PUAPPRO":
                touched.add((x.from_seq, x.from_serl))
            s.delete(x)
        s.flush()
        s.delete(po)
        removed.append(po.po_no)
    s.flush()
    sync_appro_po_qty(s, touched)
    return removed


def init_po_from_appro(s: Session, user: Principal, keys: list[tuple[int, int]]) -> dict:
    """품의 행을 프로젝트구매발주입력의 새 문서 `init`으로 바꾼다(5.6절 Jump). 구매거래처·내외자구분·통화가 같은 행끼리만 넘긴다(7.2절).

    발주수량 = 미발주수량, 납품예정일 = 요청납기일, 프로젝트·호기·WBS·품목·예산과목은 원천 행 그대로다(승계). 저장은 발주입력 화면이 한다.
    """
    from ...lookups import fill_help
    from .req_services import fill_item_rows

    pairs = load_rows(s, user, keys)
    if len({group_key(r) for _, r in pairs}) > 1:
        raise Conflict(NOT_SAME)
    mode = dc.krw_mode(s)
    first_a, first_r = pairs[0]
    ex = first_r.ex_rate or Decimal(1)
    rows = []
    for a, r in pairs:
        qty = open_po_qty(r)
        rows.append({"_state": "A", "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "wbs_key": r.wbs_key, "item_seq": r.item_seq,
                     "unit_code": r.pu_unit, "maker": r.maker, "due_date": r.due_req_date, "po_qty": qty, "price": r.price,
                     "is_vat_incl": bool(r.is_vat_incl), "vat_rate": r.vat_rate, "wh_seq": r.wh_seq,
                     "budget_acct_seq": r.budget_acct_seq, "from_kind": "PUAPPRO", "from_seq": a.appro_seq, "from_serl": r.serl,
                     "appro_no": a.appro_no,
                     **dc.calc_row(qty=qty, price=r.price, ex_rate=ex, vat_rate=r.vat_rate, is_vat_incl=bool(r.is_vat_incl), mode=mode)})
    head = {"biz_unit_seq": first_a.biz_unit_seq, "po_date": clock.today(), "dept_seq": user.dept_seq or first_a.dept_seq,
            "emp_seq": user.emp_seq or first_a.emp_seq, "in_out_kind": first_r.in_out_kind, "cust_seq": first_r.cust_seq,
            "cur_code": first_r.cur_code, "ex_rate": ex, "amd_rev": 0, **dc.head_sums(rows)}
    for f, k in (("dept_seq", "dept"), ("emp_seq", "emp"), ("cust_seq", "cust")):
        fill_help(s, [head], f, k)
    return {"head": head, "sheets": {"items": fill_item_rows(s, rows)}}
