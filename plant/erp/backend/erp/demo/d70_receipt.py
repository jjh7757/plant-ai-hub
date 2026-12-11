"""시연 3가-1. 구매납품 → 수입검사 → (검사 합격 자동)구매입고 → 입고정산(전표) (03 설계서 4.1절, 5.11·5.13·5.15절, 04 수입검사).

시연 2가 만든 발주를 실제 처리로 납품·입고·정산한다. 헤더 가공품 `PUPO202611200003`은 납품하지 않는다(납품 지연이 시연의 핵심이다).

| 일시 | 사람 | 일 |
|---|---|---|
| 2026-11-27 10:20 | 이하늘(구매팀) | 용접재료 `PUPO202611200002` 전량 납품(미검사): ER90S-B3 100 KG(Lot `HW-B3-2610-118`)·ER70S-2 300 KG(Lot `HW-70S2-2611-205`)·E7018 400 KG(Lot `HW-7018-2612-031`, MES 시연 seed의 2027-01-15 출고 Lot) |
| 2026-11-27 14:30 | 강태민(품질 검사팀) | 수입검사 합격(용해번호·성적서 대조) → 구매입고(검사자동) |
| 2026-11-30 09:40 | 이하늘 | 튜브 `PUPO202611200001` 전량 납품: T22 1,800 M Lot `HB2611-T22-0391`(용해번호 `5B1934K`), A1 2,400 M Lot `HB2611-A1-0457`(`6A2107K`) |
| 2026-11-30 14:10 | 강태민 | 수입검사 합격 → 구매입고 |
| 2026-11-30 16:30 | 황지민(재무팀) | 11월 입고정산(구매처별, 회계일 11-30) → 구매매입정산 전표(자동승인) |
| 2026-12-03 10:00 | 이하늘·강태민 | 강판 `PUPO202606260001` 중 10 TON 납품·수입검사(Lot `HB2612-P70-0118`) |
| 2026-12-08 10:30 | 이하늘·강태민 | 배관 서포트 `PUPO202610230001` 중 60 EA 납품·수입검사 |
| 2026-12-28 16:00 | 황지민 | 12월 입고정산(구매처별, 회계일 12-28) |
| 2026-11-30 23:10 | 예약 | IF-PMS-08(조달 현황): 튜브·용접재료가 `입고`로 실린다 |
| 2026-12-21 10:15 · 23:10 | 이하늘 · 예약 | 헤더 가공품 납품예정일 2026-12-28 → 2027-01-08, 그날 밤 IF-PMS-08 |
| 2027-01-07 14:20 · 23:10 | 이하늘 · 예약 | 다시 2027-01-08 → 2027-01-22, 그날 밤 IF-PMS-08 |

IF-PMS-08: 본문마다 그날까지의 입고가 실리도록 입고·정산·납품예정일 변경·밤 송신을 이 파일이 날짜순으로 한다
(납품예정일 변경과 밤 송신의 처리 자체는 `d60_purchase.py`의 `header_due_change`·`_procure_job`). 시연 2는 2026-11-20 밤 것만 보낸다.

수입검사 때 자재성적서 PDF를 Lot마다 올린다(`inspect`, 수입검사입력의 성적서첨부). 그래서 그 Lot가 출고될 때 IF-MES-09 본문에 파일 참조가 실린다.
Lot·용해번호·자재성적서번호는 MES 시연 seed(`mt/seed/s580_demo.py`)가 ERP 출고 통지로 받는 값과 같다. 강판 Lot은 시연 3가가 정했다.
입고 단가 = 발주 단가(정산 금액 = 입고 금액, 03 7.6절). 이 금액이 06 7.1절 단가계산의 입고금액이 된다(`d76_matout.py` 머리말).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..modules.pu import po_services
from ..modules.pu.models import PuDelv, PuDelvRow, PuInRow, PuPo, PuPoRow, PuSettle
from ..modules.qc.insp_services import lot_grade_floor
from ..modules.qc.models import QcInspReq
from ..modules.sy.attach_row import add_row_file
from . import util as u

ORDER = 70

BUYER, INSPECTOR = "200031", "090014"  # 이하늘(구매팀), 강태민(품질보증팀 검사팀)
SETTLER = "220018"  # 황지민(재무팀): 입고정산처리는 회계 그룹의 화면이다(03 8절, 01 seed의 프로그램별 예외)

# (납품 시각, 검사 시각, 발주번호, [(품번, 수량, LotNo, 용해번호, 자재성적서번호)])
DELIVERIES = [
    ("2026-11-27 10:20", "2026-11-27 14:30", "PUPO202611200002", [
        ("CM-ER90SB3-24", 100, "HW-B3-2610-118", "B3-61182", "HBS-MTC-2610-118"),
        ("CM-ER70S2-24", 300, "HW-70S2-2611-205", "S2-70522", "HBS-MTC-2611-205"),
        ("CM-E7018-32", 400, "HW-7018-2612-031", "E7-12031", "HBS-MTC-2612-031")]),
    ("2026-11-30 09:40", "2026-11-30 14:10", "PUPO202611200001", [
        ("RM-TB-213T22-3840", 1800, "HB2611-T22-0391", "5B1934K", "HBS-MTC-2611-0391"),
        ("RM-TB-210A1-3832", 2400, "HB2611-A1-0457", "6A2107K", "HBS-MTC-2611-0457")]),
    ("2026-12-03 10:00", "2026-12-03 15:20", "PUPO202606260001", [
        ("PL-SA516G70-P1", 10, "HB2612-P70-0118", "P70-61183", "HBS-MTC-2612-0118")]),
    ("2026-12-08 10:30", "2026-12-08 14:00", "PUPO202610230001", [
        ("SP-PIPE-SUPPORT-01", 60, None, None, None)]),
]
# (정산 시각, 회계일, 입고일 범위)
SETTLES = [("2026-11-30 16:30", "2026-11-30", ("2026-11-01", "2026-11-30")),
           ("2026-12-28 16:00", "2026-12-28", ("2026-12-01", "2026-12-31"))]


def _po_row(s, po_no: str, item_no: str) -> PuPoRow:
    po = s.scalars(select(PuPo).where(PuPo.po_no == po_no)).one()
    it = u.item_by_no(s, item_no)
    return s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq, PuPoRow.item_seq == it.item_seq)).one()


def deliver(s, at: str, po_no: str, lines: list[tuple]) -> PuDelv:
    """발주품목조회 → 납품입력(Jump 값으로) 저장. 검사구분은 품목 기본값(수입검사 대상 → 미검사)이라 저장 때 검사의뢰가 생긴다."""
    keys = [(r.po_seq, r.serl) for r in (_po_row(s, po_no, ln[0]) for ln in lines)]
    with u.as_user(s, BUYER, at) as p:
        init = po_services.init_delv_from_po(s, p, keys)
        rows = []
        for r, (item_no, qty, lot, heat, cert) in zip(init["sheets"]["items"], lines):
            row = {k: r[k] for k in ("_state", "pjt_seq", "unit_seq", "wbs_key", "item_seq", "unit_code", "maker", "price", "is_vat_incl",
                                     "vat_rate", "wh_seq", "from_kind", "from_seq", "from_serl", "insp_kind") if k in r}
            row["delv_qty"] = qty
            if lot:
                row.update(lot_no=lot, heat_no=heat, mill_cert_no=cert)
            rows.append(row)
        h = init["head"]
        head = {k: h[k] for k in ("biz_unit_seq", "dept_seq", "emp_seq", "cust_seq", "in_out_kind", "cur_code", "ex_rate")}
        head["delv_date"] = at[:10]
        res = u.screen_save(s, p, "FrmWPUPjtDelv", head=head, sheets={"items": rows})
    return s.get(PuDelv, res["key"]["delv_seq"])


def inspect(s, at: str, dv: PuDelv, lines: list[tuple]) -> None:
    """수입검사입력: 납품 행마다 전량 합격. Lot 품목은 용해번호·자재성적서번호를 성적서와 대조했다고 체크한다. 저장 = 검사 확정 → 구매입고(검사자동)."""
    drows = list(s.scalars(select(PuDelvRow).where(PuDelvRow.delv_seq == dv.delv_seq).order_by(PuDelvRow.serl)))
    pass_cd = code("6034", "합격", session=s)
    items = []
    for d, (_no, qty, lot, heat, cert) in zip(drows, lines):
        req = s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PUDELV", QcInspReq.src_seq == d.delv_seq,
                                                QcInspReq.src_serl == d.serl)).one()
        row = {"_state": "A", "insp_req_seq": req.insp_req_seq, "insp_qty": qty, "pass_qty": qty, "fail_qty": 0, "judge": pass_cd}
        if lot:
            row.update(heat_no=heat, mill_cert_no=cert, mtr_checked=True)
        items.append(row)
    with u.as_user(s, INSPECTOR, at) as p:
        # 자재성적서(MTR): 검사원이 성적서와 Lot·용해번호를 대조하며 수입검사입력 화면의 [성적서첨부]로 올린다(Lot의 `attach_group_seq`에 걸린다, 04 5.5.2절).
        # 파일 이름은 자재성적서번호, 등급은 그 Lot의 프로젝트·품목 등급(개요 4.6절). 이 파일의 참조가 자재출고 때 IF-MES-09 `files`에 실린다.
        for it in items:
            req = s.get(QcInspReq, it["insp_req_seq"])
            if req.lot_seq and it.get("mill_cert_no"):
                name = f"{it['mill_cert_no']}.pdf"
                add_row_file(s, p, "FrmWQCIncomingInsp", req.lot_seq, name, u.pdf(name), sec_grade=lot_grade_floor(s, req.lot_seq), data_origin=1,
                             content_type="application/pdf")
        head = {"biz_unit_seq": dv.biz_unit_seq, "insp_date": at[:10], "insp_dept_seq": p.dept_seq, "inspector_seq": p.emp_seq}
        u.screen_save(s, p, "FrmWQCIncomingInsp", head=head, sheets={"items": items, "results": []})


def settle(s, at: str, acc_date: str, period: tuple[str, str]) -> PuSettle:
    """입고정산처리: 그 기간의 미정산 입고 행을 구매처별로 [분개전표처리] → 전표 창(FrmWACSlipAuto) 저장. 구매매입정산 전표는 자동승인이다."""
    with u.as_user(s, SETTLER, at) as p:
        q = u.screen_query(s, p, "FrmWPUPjtSettle", cond={"biz_unit_seq": p.biz_unit_seq, "in_date_from": period[0], "in_date_to": period[1]})
        rows = [{"in_seq": r["in_seq"], "serl": r["serl"]} for r in q["sheets"]["list"]["rows"] if r.get("in_seq")]
        assert rows, f"{period} 정산할 입고 행이 없습니다"
        head = {"acc_date": acc_date, "tax_inv_date": acc_date, "evid_code": code("3007", "전자세금계산서(일반과세)", session=s),
                "settle_unit": code("5014", "구매처별", session=s), "summary": f"{acc_date[:7]} 한빛강관 매입"}
        res = u.screen_action(s, p, "FrmWPUPjtSettle", "settle", rows=rows, head=head, sheets={})
        seq = res["result"]["settle_seq"]
        key = {"origin_kind": "PUSETTLE", "origin_seq": seq}
        sq = u.screen_query(s, p, "FrmWACSlipAuto", cond={}, key=key)
        u.screen_save(s, p, "FrmWACSlipAuto", head=sq["head"], sheets={})
    st = s.get(PuSettle, seq)
    assert st.slip_seq is not None, "정산 전표가 저장되지 않았습니다"
    return st


def run(s) -> None:
    from . import d60_purchase as d60

    for d_at, i_at, po_no, lines in DELIVERIES:
        dv = deliver(s, d_at, po_no, lines)
        inspect(s, i_at, dv, lines)
        got = list(s.scalars(select(PuInRow).where(PuInRow.delv_seq == dv.delv_seq)))
        assert len(got) == len(lines), f"{po_no} 입고 행이 {len(got)}개입니다"
        if po_no == "PUPO202611200001":
            settle(s, *SETTLES[0])  # 11-30 16:30 11월 입고정산
            d60._procure_job(s, "2026-11-30 23:10")  # 튜브가 입고된 날 밤의 조달 현황
    d60.header_due_change(s, 0)  # 12-21 납품예정일 변경과 그날 밤 IF-PMS-08(12-08까지의 입고가 실린다)
    settle(s, *SETTLES[1])  # 12-28 16:00 12월 입고정산
    d60.header_due_change(s, 1)  # 2027-01-07 다시 변경과 그날 밤 IF-PMS-08
