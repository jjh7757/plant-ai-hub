"""시연 2-가. P1 프로젝트 재료자원 (02 설계서 5.6절 S33 프로젝트재료자원등록, 대조 문서 3.4절).

| 일시 | 사람 | 일 |
|---|---|---|
| 2026-05-12 10:10 | 김도윤(PM) | 프로젝트재료자원등록(`FrmWPJBom`)에서 재료자원 16행을 표준품으로 입력 → 저장 |

행의 순번은 저장 순서대로 1~16이다. PMS 시연 seed가 가정한 순번을 맞췄다: 2호기 튜브 T22 = 3번, 2호기 고압 헤더 가공품 = 7번(A01)·8번(B01).
호기를 정한 행(전용자재)은 제작대수 1, 호기가 없는 공용 행은 제작대수를 비워 호기수(4)로 계산한다(02 7.7절).
모든 행의 예산과목은 `직접재료비`다(06 7.5절의 12월 확정 원가에 간접재료비가 없고, 용접재료도 직접재료비로 나온다).
단가·수량은 "P1 직접재료비 품의 누계 1,650,000,000원"(06 7.9절)과 "12월 재료비 1호기 24,502,857(강판. 2026-12-11부터 용접재료 206,000이 더해져 24,708,857) / 2호기 18,377,143 / 공통 10,000,000원"
(06 7.5절)이 나오게 정했다(`d60_purchase.py` 머리말, 시연 3가 `d76_matout.py` 머리말).

| 순번 | 레벨 | 품번 | 호기 | 기본소요량 × 제작대수 = 총소요량 | 단가 |
|---|---|---|---|---|---|
| 1 | 1 | `PL-SA516G70-P1` 강판 | 공용 | 192 × 4 = 768 TON | 1,610,000 |
| 2 | 2 | `SP-PIPE-SUPPORT-01` 배관 서포트 | 공용 | 40 × 4 = 160 EA | 200,000 |
| 3 | 3 | `RM-TB-213T22-3840` | 2호기 | 1,800 M | 16,250 |
| 4 | 4 | `RM-TB-210A1-3832` | 2호기 | 2,400 M | 9,500 |
| 5 | 5 | `CM-ER90SB3-24` | 2호기 | 100 KG | 38,000 |
| 6 | 6 | `CM-ER70S2-24` | 2호기 | 300 KG | 12,000 |
| 7 | 7 | `PH-HPHDR-A01` | 2호기 | 2 EA | 51,000,000 |
| 8 | 8 | `PH-HPHDR-B01` | 2호기 | 1 EA | 66,300,000 |
| 9 | 9 | `CM-E7018-32` | 2호기 | 400 KG | 4,300 |
| 10~13 | 10~13 | 튜브 T22·A1 | 3호기·4호기 | T22 2,600 M / A1 3,000 M씩 | 16,250 / 9,500 |
| 14~16 | 14~16 | 용접재료 ER90SB3·ER70S2·E7018 | 3호기 | 150 / 225 / 500 KG | 38,000 / 12,000 / 4,300 |
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..modules.pj.models import PjBom, PjBudgetAcct, PjProject, PjUnit
from . import util as u

ORDER = 50

PJT_NO = "HRS-260302-001"

# (순번, 품번, 호기번호 끝 2자리 또는 None, 기본소요량, 단가, 조달구분)
BOM_ROWS = [
    (1, "PL-SA516G70-P1", None, 192, 1_610_000, "공용자재"),
    (2, "SP-PIPE-SUPPORT-01", None, 40, 200_000, "공용자재"),
    (3, "RM-TB-213T22-3840", 2, 1_800, 16_250, "전용자재"),
    (4, "RM-TB-210A1-3832", 2, 2_400, 9_500, "전용자재"),
    (5, "CM-ER90SB3-24", 2, 100, 38_000, "전용자재"),
    (6, "CM-ER70S2-24", 2, 300, 12_000, "전용자재"),
    (7, "PH-HPHDR-A01", 2, 2, 51_000_000, "전용자재"),
    (8, "PH-HPHDR-B01", 2, 1, 66_300_000, "전용자재"),
    (9, "CM-E7018-32", 2, 400, 4_300, "전용자재"),
    (10, "RM-TB-213T22-3840", 3, 2_600, 16_250, "전용자재"),
    (11, "RM-TB-210A1-3832", 3, 3_000, 9_500, "전용자재"),
    (12, "RM-TB-213T22-3840", 4, 2_600, 16_250, "전용자재"),
    (13, "RM-TB-210A1-3832", 4, 3_000, 9_500, "전용자재"),
    (14, "CM-ER90SB3-24", 3, 150, 38_000, "전용자재"),
    (15, "CM-ER70S2-24", 3, 225, 12_000, "전용자재"),
    (16, "CM-E7018-32", 3, 500, 4_300, "전용자재"),
]


def bom_by_serl() -> dict[int, tuple]:
    return {r[0]: r for r in BOM_ROWS}


def run(s) -> None:
    pjt = s.scalars(select(PjProject).where(PjProject.pjt_no == PJT_NO, PjProject.is_current == True)).one()  # noqa: E712
    units = {x.unit_no: x.unit_seq for x in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt.pjt_seq))}
    acct = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "직접재료비", PjBudgetAcct.acct_level == 2)).one()

    rows = []
    for serl, item_no, unit, base, price, proc in BOM_ROWS:
        it = u.item_by_no(s, item_no)
        row = {"_state": "A", "bom_level": str(serl), "std_item_yn": True, "proc_cd": code("7010", proc, session=s),
               "item_seq": it.item_seq, "pur_unit_seq": it.base_unit_seq, "base_qty": base, "spare_qty": 0, "unit_price": price,
               "budget_acct_seq": acct.budget_acct_seq}
        if unit:
            row["unit_seq"] = units[f"{PJT_NO}-{unit:02d}"]
            row["make_cnt"] = 1
        rows.append(row)

    with u.as_user(s, "150012", "2026-05-12 10:10") as p:
        u.screen_save(s, p, "FrmWPJBom", head={"pjt_seq": pjt.pjt_seq, "biz_unit_seq": pjt.biz_unit_seq}, sheets={"bom": rows})

    saved = {b.serl: b for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt.pjt_seq))}
    assert sorted(saved) == [r[0] for r in BOM_ROWS], sorted(saved)
    assert saved[3].item_seq == u.item_by_no(s, "RM-TB-213T22-3840").item_seq and saved[3].unit_seq == units[f"{PJT_NO}-02"]
    assert saved[7].item_seq == u.item_by_no(s, "PH-HPHDR-A01").item_seq
    assert int(saved[1].total_qty) == 768 and int(saved[2].total_qty) == 160, (saved[1].total_qty, saved[2].total_qty)
