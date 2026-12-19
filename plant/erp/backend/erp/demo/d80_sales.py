"""시연 3가-6. 1호기 납품(2026-11-15): 프로젝트거래명세서 출고 → IF-PMS-09, 세금계산서(매출) → 전표 (02 5.8절 S46~S48, 05 7.2절 3번).

| 일시 | 사람 | 일 | 번호 |
|---|---|---|---|
| 2026-11-15 09:40 | 황지민(재무팀, 회계 그룹 = 02 8.1절 [PJT영업] 매출청구 읽고쓰기) | 납품예정내역조회에서 1호기 납품품목을 골라 거래명세서 저장(창고 `P1-FG`) | ERP 채번 |
| 2026-11-15 09:45 | 황지민 | [출고/취소] → 04 판매출고 수불, 1호기 납품 표시·납품일 11-15, IF-PMS-09(출고) | |
| 2026-11-15 10:10 | 황지민 | 세금계산서(매출) 1,200,000,000 + 부가세 120,000,000(청솔에너지(주)) 저장 → [전표처리] → 자동전표 창 저장(자동승인) | |

거래명세서 번호는 ERP 채번이다(PMS 시연 seed는 `INV-2026-0042`로 가정했다 — ERP 형식이 원천이다, 대조 문서 1절).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.codes import code

from ..modules.da.models import DaWh
from ..modules.pj import sales_services as ss
from ..modules.pj.models import PjDelivItem, SlPjtInvoice, SlPjtTaxBill
from . import util as u

ORDER = 80

WHO = "220018"  # 황지민
P1 = "HRS-260202-001"


def run(s) -> None:
    from .slip_flow import pjt_of, unit_of

    pjt = pjt_of(s, P1)
    u1 = unit_of(s, f"{P1}-01")
    d = s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == pjt.pjt_seq, PjDelivItem.unit_seq == u1.unit_seq)).one()
    fg = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-FG")).one().wh_seq
    with u.as_user(s, WHO, "2026-11-15 09:40") as p:
        init = ss.init_invoice_from_deliv(s, p, [{"pjt_seq": pjt.pjt_seq, "serl": d.serl}])
        h = {k: v for k, v in init["head"].items() if not k.endswith("_nm") and not k.endswith("_cd") or k in ("local_cd", "out_kind_cd",
                                                                                                              "consign_cd", "sales_point_cd",
                                                                                                              "curr_cd")}
        h["inv_date"] = "2026-11-15"
        items = [{k: v for k, v in r.items() if not k.endswith("_nm")} | {"wh_seq": fg} for r in init["sheets"]["items"]]
        res = u.screen_save(s, p, "FrmWPJInvoice", head=h, sheets={"items": items})
    inv = s.get(SlPjtInvoice, res["key"]["inv_seq"])
    with u.as_user(s, WHO, "2026-11-15 09:45") as p:
        u.screen_action(s, p, "FrmWPJInvoice", "ship", key={"inv_seq": inv.inv_seq})
    u.mark_outbox_sent(s, delay=timedelta(seconds=30))
    s.flush()
    s.expire_all()
    assert s.get(type(u1), u1.unit_seq).is_delivered

    with u.as_user(s, WHO, "2026-11-15 10:10") as p:
        init = ss.init_bill_from_invoice(s, p, inv.inv_seq)
        h = {k: v for k, v in init["head"].items() if not k.endswith("_nm")}
        h["bill_date"] = "2026-11-15"
        if not h.get("evid_cd"):
            h["evid_cd"] = code("3007", "전자세금계산서(일반과세)", session=s)
        items = [{k: v for k, v in r.items() if not k.endswith("_nm")} for r in init["sheets"]["items"]]
        res = u.screen_save(s, p, "FrmWPJTaxBillSales", head=h, sheets={"items": items})
        bill = s.get(SlPjtTaxBill, res["key"]["bill_seq"])
        out = u.screen_action(s, p, "FrmWPJTaxBillSales", "slip", key={"bill_seq": bill.bill_seq})
        if out.get("open"):
            sq = u.screen_query(s, p, "FrmWACSlipAuto", cond={}, key=out["open"]["key"])
            u.screen_save(s, p, "FrmWACSlipAuto", head=sq["head"], sheets={})
    s.flush()
    s.expire_all()
    bill = s.get(SlPjtTaxBill, bill.bill_seq)
    sl = ss.slip_of(s, ss.ORIGIN_BILL, bill.bill_seq)  # 세금계산서의 전표는 원천(SLTAXBILL)으로 찾는다
    assert int(bill.krw_sales_amt) == 1_200_000_000 and int(bill.krw_vat_amt) == 120_000_000 and sl is not None and sl.is_approved
