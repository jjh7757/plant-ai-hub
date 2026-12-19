"""시연 3가-4. 프로젝트자재출고(호기·WBS·작업지시) → IF-MES-09, MES 자재 식별 확인(IF-MES-05) 수신 (02 5.7절 S39, 04 7.5절).

출고는 자재 담당 이하늘(`200031`, 구매/수입 그룹 = 02 8.1절 [PJT] 자재출고 읽고쓰기)이 프로젝트자재출고(`FrmWPJMatOut`) 저장으로 한다.
(04 8.1절은 [생산] 자재출고관리를 생산관리에 읽고쓰기로 주지만 그 메뉴는 02의 [PJT] 자재출고와 같은 프로세스 메뉴라 오세훈에게 주면
출고 처리까지 열린다. 02 8.1절을 따라 권한을 바꾸지 않았고, 오세훈의 출고요청은 MES 배분 뒤 구두 요청으로 보았다.)

## 11월 재료비 = 06 7.5절 (1호기 24,708,857 / 2호기 18,377,143 / 공통 10,000,000)

| 출고일 | 출고번호 | 호기 | 자재 | 수량 | 금액(결산 단가계산 결과) |
|---|---|---|---|---|---|
| 2026-11-04 | `202611040001` | 1호기 | 강판 `PL-SA516G70-P1` Lot `HB2609-P70-0087`(1호기 재고) | 16 TON | 24,502,857 |
| 2026-11-04 09:40 | `202611040002` | 1호기 | 작업지시 `202610240001`(1호기 보강 용접)에 `CM-ER70S2-24` 10 KG(Lot `HW-70S2-2609-077`), `CM-E7018-32` 20 KG(Lot `HW-7018-2609-052`) | | 120,000 + 86,000 |
| 2026-11-09 | `202611090001` | 공통(호기 미지정) | 배관 서포트 `SP-PIPE-SUPPORT-01` | 50 EA | 10,000,000 |
| 2026-11-17 | `202611170005` | 2호기 | 강판 Lot `HB2609-P70-0087`(2호기 재고) | 5 TON | 7,657,143 (풀의 마지막 출고 행: 끝전) |
| 2026-11-17 14:20 | `202611170006` | 2호기 | 0001에 `CM-ER90SB3-24` 5 KG, 0003에 `CM-ER70S2-24` 10 KG | | 190,000 + 120,000 |
| 2026-11-18 10:02 | `202611180004` | 2호기 | 0001에 `RM-TB-213T22-3840` 360 M(Lot `HB2611-T22-0391`), 0003에 `RM-TB-210A1-3832` 480 M(`HB2611-A1-0457`) | | 5,850,000 + 4,560,000 |

강판 풀(P1): 기초 25 TON 37,500,000 + 구매입고 10 TON 16,100,000 = 35 TON 53,600,000 → 단가 1,531,428.5714(06 7.1절 예와 같은 단가).
호기에 출고하려면 그 호기 축의 재고가 있어야 하므로(04 7.11절, 공통 → 호기 대체는 2차) 기초재고를 1호기 16 TON·2호기 5 TON·공통 4 TON 축에 두었다
(`d72_opening.py`). 11월 입고 10 TON(공통 축)은 출고하지 않고 기말에 남는다(기말 14 TON 21,440,000).
1호기 16 TON = 24,502,857(반올림), 2호기 5 TON = 32,160,000(= 53,600,000 × 21 ÷ 35) − 24,502,857 = 7,657,143. 튜브·용접재료·서포트는
풀 단가가 원 단위라 끝전이 없다. 2호기 합 = 7,657,143 + 10,720,000 = 18,377,143.

번호: 11-17의 0001~0004, 11-18의 0001~0003은 시나리오가 정하지 않은 다른 출고라 채번만 맞췄다(`set_next_no`).
1호기 용접재료(`202611040002`)는 1호기 축 기초재고(`d72_opening.py`)에서 나간다. 1호기 보강 용접의 용접 기록·실적은 MES 시연 seed가 원천이다
(MES `pp/seed/s897_demo_dec.py`. 2026-12-11 반영: 전에는 ERP가 1호기 용접재료를 출고한 적 없이 MES 실적만 받았다). 1호기 재료비 = 24,502,857 + 206,000.

IF-MES-05: MES 시연 seed(`mt/seed/s580_demo.py`, 1호기는 `pp/seed/s897_demo_dec.py`)의 식별표·대조 시각 그대로 받는다(대조자 2호기 박서준, 1호기 임도현).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common.codes import code

from ..modules.da.models import DaWh
from ..modules.lg.models import LgLot
from ..modules.pd.models import PdWorkorder
from ..modules.pj.models import PjMatOut
from . import util as u

ORDER = 76

MAT = "200031"  # 이하늘
P1 = "HRS-260202-001"
MES = "mes-to-erp"

# (시각, 호기 끝 2자리|None, WBS|None, [(작업지시|None, 품번, 수량, LotNo|None)], 기대 출고번호)
OUTS = [
    ("2026-11-04 09:30", 1, None, [(None, "PL-SA516G70-P1", 16, "HB2609-P70-0087")], "202611040001"),
    ("2026-11-04 09:40", 1, "4.1.3", [("202610240001", "CM-ER70S2-24", 10, "HW-70S2-2609-077"),
                                       ("202610240001", "CM-E7018-32", 20, "HW-7018-2609-052")], "202611040002"),
    ("2026-11-09 10:10", None, None, [(None, "SP-PIPE-SUPPORT-01", 50, None)], "202611090001"),
    ("2026-11-17 11:00", 2, "4.5.3", [(None, "PL-SA516G70-P1", 5, "HB2609-P70-0087")], "202611170005"),
    ("2026-11-17 14:20", 2, "4.5.3", [("202611160001", "CM-ER90SB3-24", 5, "HW-B3-2610-118"),
                                       ("202611160003", "CM-ER70S2-24", 10, "HW-70S2-2611-205")], "202611170006"),
    ("2026-11-18 10:02", 2, "4.5.3", [("202611160001", "RM-TB-213T22-3840", 360, "HB2611-T22-0391"),
                                       ("202611160003", "RM-TB-210A1-3832", 480, "HB2611-A1-0457")], "202611180004"),
]
# MES 식별표 대조(IF-MES-05): (출고번호, 행, 식별표, 대조 시각, 용해번호[, 대조자]). 본문은 MES 견본으로 받는다
TAGS = [("202611040001", 1, "MI202611040001", "2026-11-04 10:10:00", "P70-60871", "160022"),
        ("202611040002", 1, "MI202611040002", "2026-11-04 10:12:00", "S2-60977", "160022"),
        ("202611040002", 2, "MI202611040003", "2026-11-04 10:14:00", "E7-09052", "160022"),
        ("202611170006", 1, "MI202611170004", "2026-11-17 15:10:00", "B3-61182"),
        ("202611170006", 2, "MI202611170005", "2026-11-17 15:12:00", "S2-70522"),
        ("202611180004", 1, "MI202611180002", "2026-11-18 10:48:00", "5B1934K"),
        ("202611180004", 2, "MI202611180003", "2026-11-18 10:50:00", "6A2107K")]


def _lot(s, item_seq: int, lot_no: str) -> int:
    return s.scalars(select(LgLot).where(LgLot.item_seq == item_seq, LgLot.lot_no == lot_no)).one().lot_seq


def out(s, at: str, unit: int | None, wbs: str | None, lines: list[tuple]) -> PjMatOut:
    from .slip_flow import pjt_of, unit_of

    pjt = pjt_of(s, P1)
    wh = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-MAT")).one().wh_seq
    rows = []
    for wo_no, item_no, qty, lot_no in lines:
        it = u.item_by_no(s, item_no)
        r = {"_state": "A", "pjt_seq": pjt.pjt_seq, "item_seq": it.item_seq, "wh_seq": wh, "qty_unit_seq": it.base_unit_seq, "qty": qty}
        if lot_no:
            r["lot_seq"] = _lot(s, it.item_seq, lot_no)
        if unit:
            r["unit_seq"] = unit_of(s, f"{P1}-{unit:02d}").unit_seq
        if wbs:
            r["wbs_key"] = u.wbs_key(P1, wbs)
        if wo_no:
            r["wo_seq"] = s.scalars(select(PdWorkorder.wo_seq).where(PdWorkorder.wo_no == wo_no)).one()
        rows.append(r)
    with u.as_user(s, MAT, at) as p:
        head = {"biz_unit_seq": p.biz_unit_seq, "out_date": at[:10], "emp_seq": p.emp_seq, "dept_seq": p.dept_seq,
                "out_kind_cd": code("7011", "프로젝트출고", session=s)}
        res = u.screen_save(s, p, "FrmWPJMatOut", head=head, sheets={"items": rows})
    return s.get(PjMatOut, res["key"]["out_seq"])


def tag_check(s, out_no: str, serl: int, tag_no: str, at: str, heat: str, item_no: str, qty, unit_cd: str, lot_no: str, *,
              emp_no: str = "190027") -> None:
    body = {"tag_no": tag_no, "seq_no": 1, "item_no": item_no, "qty": str(qty), "unit_cd": unit_cd, "lot_no": lot_no, "heat_no": heat,
            "verify_result": "일치", "cert_heat_no": heat, "verified_emp_no": emp_no, "verified_at": at.replace(" ", "T"),
            "out_no": out_no, "out_serl": serl}
    res = u.receive(s, "IF-MES-05", body, account_id=MES, at=u.dt(at) + timedelta(seconds=20))
    assert not res.warnings, res.warnings


def run(s) -> None:
    u.set_next_no(s, "PJ_OUT", date(2026, 11, 17), 5)
    u.set_next_no(s, "PJ_OUT", date(2026, 11, 18), 4)
    lines_of = {}
    for at, unit, wbs, lines, want in OUTS:
        o = out(s, at, unit, wbs, lines)
        assert o.out_no == want, (o.out_no, want)
        lines_of[o.out_no] = lines
        u.mark_outbox_sent(s, delay=timedelta(seconds=40), only=("IF-MES-09",))
    units = {"CM-ER90SB3-24": "KG", "CM-ER70S2-24": "KG", "CM-E7018-32": "KG", "RM-TB-213T22-3840": "M", "RM-TB-210A1-3832": "M",
             "PL-SA516G70-P1": "TON"}
    for out_no, serl, tag_no, at, heat, *who in TAGS:
        _wo, item_no, qty, lot_no = lines_of[out_no][serl - 1]
        tag_check(s, out_no, serl, tag_no, at, heat, item_no, qty, units[item_no], lot_no, **({"emp_no": who[0]} if who else {}))
