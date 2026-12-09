"""기타입출고(기타출고입력 `FrmWLGEtcOut`, 2차의 기타입고입력 `FrmWLGEtcIn`)가 같이 쓰는 처리 (ERP 04 5.6.7절, 6.7절 `lg_etc_inout`·`lg_etc_inout_row`).

- 입출고구분(`io_dir`): +1 기타입고, −1 기타출고. 입출고유형(`etc_kind`): 기타출고는 6023 기타출고구분, 기타입고는 6021 기타입고구분.
- 수불은 `services.record_ledger`(원천 `LGETC`)로만 쓴다. 전표는 이 문서에서 만들지 않는다. 06 결산의 기타입출고전표처리가
  `kind_account`(6023 소분류의 추가 열 `처리계정`)를 읽어 전표를 만들고 `services.set_etc_slip`으로 전표번호를 되쓴다.
"""

from __future__ import annotations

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

    이 문서의 행이 가리키는 부적합에는 이 문서를 적고, 더는 가리키지 않는 부적합의 칸은 비운다(행 삭제·문서 삭제). 부적합은 MES가 원천이라
    이 칸만 ERP가 채운다. 같은 04 모듈의 테이블이다.
    """
    from ..qc.models import QcNcr

    now = {r.ncr_seq for r in doc_rows(s, etc_seq) if r.ncr_seq}
    for n in s.scalars(select(QcNcr).where((QcNcr.ncr_seq.in_(now or [-1])) | (QcNcr.scrap_etc_seq == etc_seq))):
        if n.ncr_seq in now:
            n.scrap_etc_seq = etc_seq
        elif n.scrap_etc_seq == etc_seq:
            n.scrap_etc_seq = None
    s.flush()
