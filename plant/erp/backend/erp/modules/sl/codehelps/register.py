"""영업의 등록형 확장점 등록 (개요 6절).

`autodiscover`가 `codehelps/` 폴더의 파일을 모두 불러오므로 불러오는 것만으로 등록된다.

- `register_in_use_check`: 견적·서비스 문서가 쓰는 거래처·품목·창고·사원을 지우지 못하게 한다.
- `register_slip_origin("SLSERVICE")`: 서비스매출 전표(전표유형 `서비스매출`, 자동분개)가 전표입력(자동전표) 창에서 저장되면
  05가 서비스 접수에 `slip_seq`·`slip_no`를 적게 한다. 서비스매출은 "전표에서 삭제불가"라 `on_deleted`는 쓰지 않는다
  (서비스처리의 [전표취소]가 `delete_auto_slip`을 부르고 접수의 전표 칸은 서비스처리가 스스로 비운다).
"""

from __future__ import annotations

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from erp.modules.ac.services import register_slip_origin
from erp.modules.da.services import register_in_use_check

from ..models import SlEstimate, SlEstimateRow, SlService, SlServiceHist

ORIGIN_SERVICE = "SLSERVICE"


def _cust_in_use(s: Session, cust_seq: int) -> str | None:
    if s.scalar(select(exists().where(SlEstimate.cust_seq == cust_seq))):
        return "견적에 쓰인 거래처입니다"
    if s.scalar(select(exists().where(SlService.cust_seq == cust_seq))):
        return "서비스 접수에 쓰인 거래처입니다"
    return None


def _item_in_use(s: Session, item_seq: int) -> str | None:
    if s.scalar(select(exists().where(SlEstimateRow.item_seq == item_seq))):
        return "견적에 쓰인 품목입니다"
    if s.scalar(select(exists().where(SlServiceHist.item_seq == item_seq))):
        return "서비스 사용부품으로 쓰인 품목입니다"
    return None


def _wh_in_use(s: Session, wh_seq: int) -> str | None:
    return "서비스 사용부품에 쓰인 창고입니다" if s.scalar(select(exists().where(SlServiceHist.wh_seq == wh_seq))) else None


def _emp_in_use(s: Session, emp_seq: int) -> str | None:
    used = (SlEstimate.emp_seq == emp_seq, SlService.rcpt_emp_seq == emp_seq, SlService.proc_emp_seq == emp_seq,
            SlServiceHist.emp_seq == emp_seq)
    for model, cond in zip((SlEstimate, SlService, SlService, SlServiceHist), used):
        if s.scalar(select(exists().where(cond))):
            return "견적·서비스 담당자로 쓰인 사원입니다"
    return None


def _service_posted(s: Session, origin_seq: int, slip_seq: int, slip_no: str) -> None:
    svc = s.get(SlService, origin_seq)
    if svc is not None:
        svc.slip_seq, svc.slip_no = slip_seq, slip_no


register_in_use_check("da_cust", _cust_in_use)
register_in_use_check("da_item", _item_in_use)
register_in_use_check("da_wh", _wh_in_use)
register_in_use_check("hr_emp", _emp_in_use)
register_slip_origin(ORIGIN_SERVICE, on_posted=_service_posted)
