"""창고등록 (ERP 01 5.55절) — 견본: 머리 없이 시트만 있는 입력 화면.

- 조회: 조건으로 거른 창고 전부를 시트에 낸다(`head: null`).
- 저장: 시트의 `_state` 행만 온다. A/U/D를 `save_rows`로 처리하고 행마다 규칙을 검사한다.
- 규칙: 창고코드 유일(7.6절), 창고종류 `외주처창고`면 외주거래처 필수 + 외주처 종류인 거래처,
  다른 모듈 문서가 쓰는(수불이 있는) 창고는 지울 수 없음(04가 `register_in_use_check("da_wh", …)`로 검사를 단다),
  저장하면 생산 사업단위의 창고를 IF-MES-01 대기열에 쌓음(9.4절).
- 변경 이력은 모델의 `__change_log__`로 자동으로 남는다(7.8절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...ifm.interfaces.master import enqueue_master
from ..models import DaWh
from ..services import has_cust_kind, in_use_reason, is_mes_target_wh, mes_wh_row

COLS = [
    F("wh_seq", "창고", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("wh_cd", "창고코드", required=True, key_edit=True, width=90),
    F("wh_name", "창고명", required=True, width=160),
    F("wh_kind", "창고구분", "code", major="1110", required=True),
    F("wh_type", "창고종류", "code", major="1111", required=True),
    F("cust_seq", "외주거래처", "help", help="cust"),
    F("charge_dept_seq", "담당부서", "help", help="dept"),
    F("charge_emp_seq", "담당자", "help", help="emp", help_ctx=["charge_dept_seq"]),
    F("is_avail", "가용재고포함", "check", default=True),
    F("sort_order", "순서", "int", width=60),
    F("use_yn", "사용여부", "check", default=True),
    # 낙관적 잠금용: 행마다 실어 보내고 서버가 DB 값과 대조한다(읽기 전용이라 저장 값으로 쓰지 않는다)
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWDAWh")
class WhScreen(Screen):
    name = "창고등록"
    kind = "입력"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
        F("wh_name", "창고명"),
        F("wh_type", "창고종류", "code", major="1111"),
    ]
    sheets = [Sheet(id="sheet1", label="창고", key=["wh_seq"], columns=COLS)]
    # 머리가 없으므로 시트에서 고른 행의 wh_seq가 변경내역의 키다(규격 2.5절)
    change_log = ChangeLog(tables=["da_wh"], key="wh_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(DaWh).order_by(DaWh.biz_unit_seq, DaWh.sort_order, DaWh.wh_cd)
        if cond.get("biz_unit_seq"):
            q = q.where(DaWh.biz_unit_seq == cond["biz_unit_seq"])
        if cond.get("wh_name"):
            q = q.where(DaWh.wh_name.contains(cond["wh_name"]))
        if cond.get("wh_type"):
            q = q.where(DaWh.wh_type == cond["wh_type"])
        rows = [{c.name: getattr(w, c.name) for c in COLS} for w in ctx.session.scalars(q)]
        s = ctx.session
        fill_help(s, rows, "biz_unit_seq", "biz_unit")
        fill_help(s, rows, "cust_seq", "cust")
        fill_help(s, rows, "charge_dept_seq", "dept")
        fill_help(s, rows, "charge_emp_seq", "emp")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        outsource = code("1111", "외주처창고")

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") == "A" and row.get("wh_cd"):
                dup = s.scalars(select(DaWh).where(DaWh.wh_cd == row["wh_cd"])).first()
                if dup is not None:
                    errs.add("sheet1", i, "wh_cd", f"창고코드 {row['wh_cd']}가 이미 있습니다.")
            if row.get("wh_type") == outsource:
                if not row.get("cust_seq"):
                    errs.add("sheet1", i, "cust_seq", "외주처창고는 외주거래처가 필수입니다.")
                elif not has_cust_kind(s, row["cust_seq"], "외주처"):
                    errs.add("sheet1", i, "cust_seq", "외주거래처는 거래처종류에 외주처가 있어야 합니다.")

        def before_delete(w: DaWh, i: int) -> None:
            reason = in_use_reason(s, "da_wh", w.wh_seq)
            if reason:
                raise Conflict(f"창고 {w.wh_cd}는 지울 수 없습니다: {reason}")

        saved = save_rows(s, DaWh, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["wh_seq"],
                          validate=validate, before_delete=before_delete)
        s.flush()
        for w in saved:
            if is_mes_target_wh(s, w):
                enqueue_master("IF-MES-01", "warehouses", w.wh_cd, mes_wh_row(s, w), src=("da_wh", w.wh_seq))
        _ = code_name
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
