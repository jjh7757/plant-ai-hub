"""등록형 확장점 등록 (개요 6절 표의 05 몫 중 05 테이블만 읽으면 되는 것).

`autodiscover`가 `codehelps/` 폴더의 파일을 모두 불러오므로 불러오는 것만으로 등록된다.

- `register_in_use_check`: ERP 01 화면이 지우기 전에 "문서가 쓰는가"를 묻는다. 05 문서(전표·계좌·마감·자동전표환경설정)가
  쓰는 회계단위·전표관리단위·거래처·사원·부서를 막는다.
- `register_item_unit_use_check`(문서가 쓴 단위의 환산값 변경 막기)는 05 문서가 품목 단위를 저장하는 칸이 없어(견적 호기표시는
  글, 서비스 부품은 품목·수량뿐) 등록하지 않는다.
- 결재 처리(`@appr_body`·`@appr_confirm`)는 전표 승인 본문이라 다음 단계의 `approvals/`에 만든다.
"""

from __future__ import annotations

from sqlalchemy import exists, select

from erp.modules.da.services import register_in_use_check

from ..models import AcAutoSlipCfg, AcBankAccount, AcBizClose, AcClose, AcSlip, AcSlipRow


def _acc_unit_in_use(s, acc_unit_seq: int) -> str | None:
    if s.scalar(select(exists().where(AcSlip.acc_unit_seq == acc_unit_seq))):
        return "전표가 있는 회계단위입니다"
    for model, msg in ((AcBankAccount, "금융기관 계좌가 있는 회계단위입니다"), (AcClose, "회계월마감 기록이 있는 회계단위입니다"),
                       (AcBizClose, "업무마감 기록이 있는 회계단위입니다"), (AcAutoSlipCfg, "자동전표환경설정이 있는 회계단위입니다")):
        if s.scalar(select(exists().where(model.acc_unit_seq == acc_unit_seq))):
            return msg
    return None


def _slip_unit_in_use(s, slip_unit_seq: int) -> str | None:
    return "전표가 있는 전표관리단위입니다" if s.scalar(select(exists().where(AcSlip.slip_unit_seq == slip_unit_seq))) else None


def _cust_in_use(s, cust_seq: int) -> str | None:
    return "전표에 쓰인 거래처입니다" if s.scalar(select(exists().where(AcSlipRow.cust_seq == cust_seq))) else None


def _emp_in_use(s, emp_seq: int) -> str | None:
    return "전표 기표자로 쓰인 사원입니다" if s.scalar(select(exists().where(AcSlip.emp_seq == emp_seq))) else None


register_in_use_check("da_acc_unit", _acc_unit_in_use)
register_in_use_check("da_slip_unit", _slip_unit_in_use)
register_in_use_check("da_cust", _cust_in_use)
register_in_use_check("hr_emp", _emp_in_use)
