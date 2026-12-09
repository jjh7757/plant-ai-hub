"""검사항목등록 (ERP 04 5.2.1절) — 탭 셋(검사항목·불량유형·불량원인)이 모두 시트인 입력 화면.

- 조회조건: 검사항목명, 검사종류(수입·공정·최종), 사용여부. 검사항목 탭에만 걸리고 불량유형·불량원인은 사용여부만 따른다.
- 규칙: 코드는 회사 안에서 유일하다. 하한은 상한을 넘을 수 없다. 공정별검사항목이 쓰는 검사항목은 공정검사 체크를 끌 수 없다(5.2.2절).
  공정별검사항목·불량유형·검사 결과·부적합이 쓰는 코드는 지우지 않고 사용여부를 끈다(삭제 거절).
- 저장하면 IF-MES-01 `insp-items`·`defect-types`·`defect-causes`를 쌓는다. MES의 검사·부적합 입력은 이 코드만 쓴다(연동 계약 2.2절).
  지운 코드는 보낸 적이 있을 때만 `deleted`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, Tab, save_rows, screen

from ....lookups import fill_help
from ...pd.services import used_in
from ..interfaces.master import (
    enqueue_defect_cause, enqueue_defect_type, enqueue_deleted_defect_cause, enqueue_deleted_defect_type,
    enqueue_deleted_insp_item, enqueue_insp_item,
)
from ..models import QcDefectCause, QcDefectType, QcInspItem

KIND_FLAG = {"수입검사": QcInspItem.is_incoming, "공정검사": QcInspItem.is_process, "최종검사": QcInspItem.is_final}
UPD = F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True)

ITEM_COLS = [
    F("insp_item_seq", "검사항목", "int", hidden=True),
    F("insp_item_cd", "검사항목코드", required=True, key_edit=True, width=100),
    F("insp_item_name", "검사항목명", required=True, width=180),
    F("is_incoming", "수입검사", "check", width=65),
    F("is_process", "공정검사", "check", width=65),
    F("is_final", "최종검사", "check", width=65),
    F("method", "검사방법", width=90),
    F("judge_kind", "판정방식", "select", options=[{"value": "P", "label": "합부"}, {"value": "N", "label": "수치"}], width=80),
    F("std_value", "기준값", width=90),
    F("lower_limit", "하한", "qty", width=80),
    F("upper_limit", "상한", "qty", width=80),
    F("unit_name", "단위", width=60),
    F("use_yn", "사용여부", "check", default=True, width=70),
    UPD,
]
TYPE_COLS = [
    F("defect_type_seq", "불량유형", "int", hidden=True),
    F("defect_type_cd", "불량유형코드", required=True, key_edit=True, width=110),
    F("defect_type_name", "불량유형명", required=True, width=180),
    F("insp_item_seq", "관련 검사항목", "help", help="insp_item", width=170),
    F("use_yn", "사용여부", "check", default=True, width=70),
    UPD,
]
CAUSE_COLS = [
    F("defect_cause_seq", "불량원인", "int", hidden=True),
    F("defect_cause_cd", "불량원인코드", required=True, key_edit=True, width=110),
    F("defect_cause_name", "불량원인명", required=True, width=180),
    F("use_yn", "사용여부", "check", default=True, width=70),
    UPD,
]


def _use_cond(q, model, cond: dict):
    if cond.get("use_yn") not in (None, ""):
        q = q.where(model.use_yn == (str(cond["use_yn"]) in ("1", "True", "true")))
    return q


@screen("FrmWQCInspItem")
class InspItemScreen(Screen):
    name = "검사항목등록"
    kind = "입력"
    cond = [F("insp_item_name", "검사항목명"),
            F("insp_kind", "검사종류", "select", options=[{"value": k, "label": k} for k in KIND_FLAG]),
            F("use_yn", "사용여부", "select", options=[{"value": "1", "label": "사용"}, {"value": "0", "label": "미사용"}])]
    tabs = [Tab(id="t1", label="검사항목", blocks=["item"]), Tab(id="t2", label="불량유형", blocks=["defect_type"]),
            Tab(id="t3", label="불량원인", blocks=["defect_cause"])]
    sheets = [Sheet(id="item", label="검사항목", key=["insp_item_seq"], columns=ITEM_COLS),
              Sheet(id="defect_type", label="불량유형", key=["defect_type_seq"], columns=TYPE_COLS),
              Sheet(id="defect_cause", label="불량원인", key=["defect_cause_seq"], columns=CAUSE_COLS)]
    change_log = ChangeLog(tables=["qc_insp_item", "qc_defect_type", "qc_defect_cause"], key="insp_item_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(QcInspItem).order_by(QcInspItem.insp_item_cd)
        if cond.get("insp_item_name"):
            q = q.where(QcInspItem.insp_item_name.contains(cond["insp_item_name"]))
        if cond.get("insp_kind") in KIND_FLAG:
            q = q.where(KIND_FLAG[cond["insp_kind"]] == True)  # noqa: E712
        items = [{c.name: getattr(i, c.name) for c in ITEM_COLS} for i in s.scalars(_use_cond(q, QcInspItem, cond))]
        types = [{c.name: getattr(d, c.name) for c in TYPE_COLS} for d in
                 s.scalars(_use_cond(select(QcDefectType).order_by(QcDefectType.defect_type_cd), QcDefectType, cond))]
        causes = [{c.name: getattr(d, c.name) for c in CAUSE_COLS} for d in
                  s.scalars(_use_cond(select(QcDefectCause).order_by(QcDefectCause.defect_cause_cd), QcDefectCause, cond))]
        fill_help(s, types, "insp_item_seq", "insp_item")
        return {"head": None, "sheets": {"item": {"rows": items}, "defect_type": {"rows": types}, "defect_cause": {"rows": causes}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = 0

        def dup_check(model, col, block):
            seen: set[str] = set()

            def validate(row: dict, i: int, errs: Errors) -> None:
                if row.get("_state") == "A" and row.get(col.key):
                    cd = str(row[col.key]).strip()
                    if cd in seen or s.scalars(select(col).where(col == cd)).first() is not None:
                        errs.add(block, i, col.key, f"코드 {cd}가 이미 있습니다.")
                    seen.add(cd)
            return validate

        # 검사항목
        base_validate = dup_check(QcInspItem, QcInspItem.insp_item_cd, "item")

        def validate_item(row: dict, i: int, errs: Errors) -> None:
            base_validate(row, i, errs)
            lo, hi = row.get("lower_limit"), row.get("upper_limit")
            if lo is not None and hi is not None and lo > hi:
                errs.add("item", i, "lower_limit", "하한은 상한보다 클 수 없습니다.")
            if row.get("_state") == "U" and "is_process" in row and not row["is_process"]:
                it = s.get(QcInspItem, row.get("insp_item_seq"))
                if it is not None and it.is_process and used_in(s, "insp_item_seq", it.insp_item_seq, only=("qc_proc_insp_item",)):
                    errs.add("item", i, "is_process", f"검사항목 {it.insp_item_cd}은(는) 공정별검사항목이 쓰고 있어 공정검사 체크를 끌 수 없습니다.")

        def delete_item(it: QcInspItem, i: int) -> None:
            used = used_in(s, "insp_item_seq", it.insp_item_seq)
            if used:
                raise Conflict(f"검사항목 {it.insp_item_cd}은(는) {used}에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            enqueue_deleted_insp_item(s, it)

        saved = save_rows(s, QcInspItem, sheets.get("item", []), parent={}, fields=ITEM_COLS, block="item", serl=None,
                          key=["insp_item_seq"], validate=validate_item, before_delete=delete_item)
        for it in saved:
            enqueue_insp_item(s, it)
        n += len(saved)

        # 불량유형
        def delete_type(d: QcDefectType, i: int) -> None:
            used = used_in(s, "defect_type_seq", d.defect_type_seq)
            if used:
                raise Conflict(f"불량유형 {d.defect_type_cd}은(는) {used}에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            enqueue_deleted_defect_type(s, d)

        def validate_type(row: dict, i: int, errs: Errors) -> None:
            dup_type(row, i, errs)
            if row.get("insp_item_seq") and s.get(QcInspItem, row["insp_item_seq"]) is None:
                errs.add("defect_type", i, "insp_item_seq", "없는 검사항목입니다.")

        dup_type = dup_check(QcDefectType, QcDefectType.defect_type_cd, "defect_type")
        saved = save_rows(s, QcDefectType, sheets.get("defect_type", []), parent={}, fields=TYPE_COLS, block="defect_type",
                          serl=None, key=["defect_type_seq"], validate=validate_type, before_delete=delete_type)
        for d in saved:
            enqueue_defect_type(s, d)
        n += len(saved)

        # 불량원인
        def delete_cause(d: QcDefectCause, i: int) -> None:
            used = used_in(s, "defect_cause_seq", d.defect_cause_seq)
            if used:
                raise Conflict(f"불량원인 {d.defect_cause_cd}은(는) {used}에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            enqueue_deleted_defect_cause(s, d)

        saved = save_rows(s, QcDefectCause, sheets.get("defect_cause", []), parent={}, fields=CAUSE_COLS, block="defect_cause",
                          serl=None, key=["defect_cause_seq"],
                          validate=dup_check(QcDefectCause, QcDefectCause.defect_cause_cd, "defect_cause"), before_delete=delete_cause)
        for d in saved:
            enqueue_defect_cause(s, d)
        n += len(saved)
        return {"key": None, "message": f"저장했습니다({n}건)."}
