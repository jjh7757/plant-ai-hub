"""자재등록 (ERP 01 5.49절) — 자재 자산분류의 품목. 몸체는 `item_common.py`(품목등록과 공유)."""

from __future__ import annotations

from plant_common.screen import screen

from .item_common import ItemScreenBase


@screen("FrmWDAMaterial")
class MaterialScreen(ItemScreenBase):
    name = "자재등록"


MaterialScreen.build("자재", "품목등록", insp_default=True)  # 수입검사여부 기본값: 자재는 켜짐(5.48절)
