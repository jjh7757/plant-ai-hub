"""품목등록 (ERP 01 5.48절) — 제상품 자산분류의 품목. 몸체는 `item_common.py`(자재등록과 공유)."""

from __future__ import annotations

from plant_common.screen import screen

from .item_common import ItemScreenBase


@screen("FrmWDAItem")
class ItemScreen(ItemScreenBase):
    name = "품목등록"


ItemScreen.build("제상품", "자재등록", insp_default=False)  # 수입검사여부 기본값: 제상품은 꺼짐(5.48절)
