"""기타입출고(기타출고입력 `FrmWLGEtcOut`, 2차의 기타입고입력 `FrmWLGEtcIn`)가 같이 쓰는 처리 (ERP 04 5.6.7절, 6.7절 `lg_etc_inout`·`lg_etc_inout_row`).

- 입출고구분(`io_dir`): +1 기타입고, −1 기타출고. 입출고유형(`etc_kind`): 기타출고는 6023 기타출고구분, 기타입고는 6021 기타입고구분.
- 수불은 `services.record_ledger`(원천 `LGETC`)로만 쓴다. 전표는 이 문서에서 만들지 않는다. 06 결산의 기타입출고전표처리가
  `kind_account`(6023 소분류의 추가 열 `처리계정`)를 읽어 전표를 만들고 `services.set_etc_slip`으로 전표번호를 되쓴다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Errors

from ...lookups import fill_help
from ..da.models import DaItem
from .models import LgEtcInout, LgEtcInoutRow, LgLot

SRC_KIND = "LGETC"
DIR_IN, DIR_OUT = 1, -1
KIND_MAJOR = {DIR_IN: "6021", DIR_OUT: "6023"}
IO_KIND_NAME = {DIR_IN: "기타입고", DIR_OUT: "기타출고"}
FROM_SERVICE = "SLSVC"  # 05 서비스 처리내역(`sl_service_hist`)에서 넘어온 행


def kind_account(s: Session, etc_kind: str) -> int | None:
    """기타출고구분(6023) 소분류의 처리계정(05 계정과목 키). 값이 비어 있으면 `None`(06 결산 전에 채워야 한다, `seed/s675…`)."""
    from ..sy.models import SyMinorCode

    minor = s.get(SyMinorCode, etc_kind)
    return int(minor.attr1) if minor is not None and minor.attr1 and minor.attr1.isdigit() else None


def resolve_cost_center(s: Session, head: dict, errs: Errors) -> int | None:
    """머리의 코스트센터. 비어 있으면 사용부서의 코스트센터를 06이 찾아 준다(`co.services.find_cost_center`). 못 찾으면 비워 둔다.

    사용자가 고른 코스트센터는 있고 사용 중인 것이어야 한다.
    """
    from ..co import services as co
    from ..co.models import CoCostCenter

    if head.get("cc_seq"):
        cc = s.get(CoCostCenter, int(head["cc_seq"]))
        if cc is None:
            errs.add("head", None, "cc_seq", "없는 코스트센터입니다.")
        elif not cc.use_yn:
            errs.add("head", None, "cc_seq", "사용을 중지한 코스트센터입니다.")
        return int(head["cc_seq"])
    if head.get("use_dept_seq"):
        found = co.find_cost_center(s, "부서", int(head["use_dept_seq"]))
        if found and found["use_yn"]:
            return found["cc_seq"]
    return None


def check_item_lot(s: Session, row: dict, i: int, errs: Errors, block: str = "items") -> DaItem | None:
    """행의 품목이 있고, Lot 관리 품목이면 그 품목의 Lot이 있어야 한다(7.11절). 품목을 돌려준다."""
    it = s.get(DaItem, int(row["item_seq"])) if row.get("item_seq") else None
    if it is None:
        errs.add(block, i, "item_seq", "없는 품목입니다.")
        return None
    if it.is_lot:
        lot = s.get(LgLot, int(row["lot_seq"])) if row.get("lot_seq") else None
        if lot is None:
            errs.add(block, i, "lot_seq", "Lot 관리 품목은 LotNo가 필수입니다.")
        elif lot.item_seq != it.item_seq:
            errs.add(block, i, "lot_seq", "이 품목의 Lot이 아닙니다.")
    return it


def from_numbers(s: Session, rows: list[dict]) -> None:
    """원천번호 표시 칸 `from_no`. 05 서비스 처리내역이면 서비스접수번호, 그 밖은 `종류-키-행`."""
    from ..sl.models import SlService

    svc = {r["from_seq"] for r in rows if r.get("from_kind") == FROM_SERVICE and r.get("from_seq")}
    nos = {x.service_seq: x.service_no for x in s.scalars(select(SlService).where(SlService.service_seq.in_(svc or [-1])))} if svc else {}
    for r in rows:
        if not r.get("from_kind"):
            r["from_no"] = None
        elif r["from_kind"] == FROM_SERVICE and nos.get(r.get("from_seq")):
            r["from_no"] = f"{nos[r['from_seq']]}-{r.get('from_serl')}"
        else:
            r["from_no"] = f"{r['from_kind']}-{r.get('from_seq')}-{r.get('from_serl')}"


def decorate_rows(s: Session, rows: list[dict]) -> list[dict]:
    """명세 행의 표시 칸: 품명·품번·규격·단위, 창고, Lot, 프로젝트, 호기, 부적합번호, 원천번호."""
    from . import stock_services as ss

    fill_help(s, rows, "item_seq", "item")
    ss.fill_items(s, rows)
    fill_help(s, rows, "wh_seq", "wh")
    fill_help(s, rows, "lot_seq", "lot")
    fill_help(s, rows, "pjt_seq", "pjt")
    fill_help(s, rows, "unit_seq", "pj_unit")
    fill_help(s, rows, "ncr_seq", "lg_ncr")
    from_numbers(s, rows)
    return rows


def doc_rows(s: Session, etc_seq: int) -> list[LgEtcInoutRow]:
    return list(s.scalars(select(LgEtcInoutRow).where(LgEtcInoutRow.etc_seq == etc_seq).order_by(LgEtcInoutRow.serl)))


def get_doc(s: Session, etc_seq: int, io_dir: int) -> LgEtcInout | None:
    e = s.get(LgEtcInout, etc_seq)
    return e if e is not None and e.io_dir == io_dir else None


def link_ncr(s: Session, etc_seq: int) -> None:
    """부적합(`qc_ncr.scrap_etc_seq`)에 폐기 기타출고번호를 돌려준다(5.5.5절: 두 처리의 번호가 부적합조회에 돌아와 보인다).

    이 문서의 행이 가리키는 부적합에는 이 문서를 적고, 더는 가리키지 않는 부적합의 칸은 비운다(행 삭제·문서 삭제). 부적합의 칸을 쓰는 것은
    04 품질의 처리(`qc.services.link_scrap_etc`)다.
    """
    from ..qc import services as qc

    qc.link_scrap_etc(s, etc_seq=etc_seq, ncr_seqs={r.ncr_seq for r in doc_rows(s, etc_seq) if r.ncr_seq})


def check_ncr_row(s: Session, user, e: LgEtcInout, row: dict, i: int, errs: Errors, block: str = "items") -> None:
    """행의 부적합번호 검사(5.5.5·5.6.7절). `row`는 저장될 값(고치는 행이면 옛 값에 요청 값을 얹은 것)이다.

    부적합의 프로젝트 권한(없으면 `Forbidden`), 처리유형이 `폐기`이고 처리유형확정, 기타출고구분 `불량폐기`, 이미 다른 기타출고에 연결되지 않았는지(자기 문서는 허용),
    행의 프로젝트·호기·Lot·품목·수량이 부적합과 맞는지(부적합에 그 값이 있을 때만).
    """
    from ..pd.models import PdWorkorder
    from ..pd.req_services import forbid_project
    from ..qc.models import QcNcr
    from plant_common.codes import code, code_name

    n = s.get(QcNcr, int(row["ncr_seq"]))
    if n is None:
        errs.add(block, i, "ncr_seq", "없는 부적합입니다.")
        return
    forbid_project(s, user, n.pjt_seq, "권한이 없는 프로젝트의 부적합입니다.")
    if code_name(n.disp_kind, session=s) != "폐기":
        errs.add(block, i, "ncr_seq", f"처리유형이 폐기인 부적합만 기타출고에 연결할 수 있습니다({n.ncr_no}).")
    elif not n.disp_confirmed:
        errs.add(block, i, "ncr_seq", f"처리유형확정 전인 부적합입니다. MES 품질책임자가 처리유형을 정한 뒤에 연결하십시오({n.ncr_no}).")
    if e.etc_kind != code("6023", "불량폐기", session=s):
        errs.add(block, i, "ncr_seq", "부적합번호가 있는 행은 입출고유형이 불량폐기인 문서에만 둘 수 있습니다.")
    if n.scrap_etc_seq and n.scrap_etc_seq != e.etc_seq:
        errs.add(block, i, "ncr_seq", f"부적합 {n.ncr_no}은(는) 이미 다른 기타출고에 연결돼 있습니다.")
    if n.pjt_seq and row.get("pjt_seq") != n.pjt_seq:
        errs.add(block, i, "pjt_seq", f"부적합 {n.ncr_no}의 프로젝트와 행의 프로젝트가 다릅니다.")
    elif n.pjt_seq and n.unit_seq and row.get("unit_seq") != n.unit_seq:
        errs.add(block, i, "unit_seq", f"부적합 {n.ncr_no}의 호기와 행의 호기가 다릅니다.")
    lot = s.get(LgLot, n.lot_seq) if n.lot_seq else None
    wo = s.get(PdWorkorder, n.wo_seq) if n.wo_seq else None
    want_item = lot.item_seq if lot else (wo.item_seq if wo else None)
    if want_item is not None and row.get("item_seq") != want_item:
        errs.add(block, i, "item_seq", f"부적합 {n.ncr_no}의 폐기 품목과 행의 품목이 다릅니다.")
    if lot is not None and row.get("lot_seq") != lot.lot_seq:
        errs.add(block, i, "lot_seq", f"부적합 {n.ncr_no}의 대상 Lot과 행의 Lot이 다릅니다.")
    if n.qty is not None and row.get("qty") is not None and Decimal(str(row["qty"])) != Decimal(str(n.qty)):
        errs.add(block, i, "qty", f"부적합 {n.ncr_no}의 폐기 수량({n.qty:f})과 행의 수량이 다릅니다.")


def check_origin_row(s: Session, user, row: dict, i: int, errs: Errors, block: str = "items") -> None:
    """새 행의 원천(`from_kind`·`from_seq`·`from_serl`) 검사(5.6.7절): 정해진 종류(05 서비스 처리내역)이고 그 행이 있어야 하며, 그 서비스의 프로젝트 권한이 있어야 한다."""
    from ..pd.req_services import forbid_project
    from ..sl.models import SlService, SlServiceHist

    kind = row.get("from_kind")
    if not kind:
        return
    if kind != FROM_SERVICE:
        errs.add(block, i, "from_kind", f"알 수 없는 원천 종류입니다: {kind}")
        return
    hist = s.get(SlServiceHist, (int(row["from_seq"]), int(row["from_serl"]))) if row.get("from_seq") and row.get("from_serl") else None
    if hist is None:
        errs.add(block, i, "from_seq", "원천인 서비스 처리내역 행이 없습니다.")
        return
    svc = s.get(SlService, hist.service_seq)
    if svc is not None:
        forbid_project(s, user, svc.pjt_seq, "권한이 없는 프로젝트의 서비스입니다.")
