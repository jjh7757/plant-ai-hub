"""사업단위등록 (ERP 01 5.4절) — 시트만 있는 입력 화면.

- 조회조건: 회계단위, 사업단위명. 시트: 사업단위코드★, 사업단위명★, 회계단위★, 사업자★, 사업단위구분★, 생산여부, 주소, 순서, 사용여부.
- 규칙: 코드 유일(7.6절). 회계단위는 사업단위에 문서가 생긴 뒤 바꿀 수 없다(조직 구조 테이블이 아닌 `biz_unit_seq` 행이 있으면 문서로 본다,
  다른 모듈은 `register_in_use_check("da_biz_unit", …)`로도 막을 수 있다). `생산여부`가 켜진 사업단위만 IF-MES-01로 보낸다.
  저장하면 IF-GW-01·IF-PMS-01(생산이면 IF-MES-01)을 대기열에 쌓는다(`hr/org_sync.py`).
- 설계서에 지우기 규칙은 없다. 부서·사원·발령·문서가 쓰는 사업단위는 지울 수 없게 막고 사용여부를 끄라고 알린다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaAccUnit, DaBizReg, DaBizUnit, DaDept
from ...da.services import in_use_reason
from ...hr.models import HrEmp, HrOrder
from ...hr.org_sync import push_biz_unit
from ..org_services import biz_unit_has_documents

COLS = [
    F("biz_unit_seq", "사업단위", "int", hidden=True),
    F("biz_unit_cd", "사업단위코드", required=True, key_edit=True, width=90),
    F("biz_unit_name", "사업단위명", required=True, width=140),
    F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit", width=140),
    F("biz_reg_seq", "사업자", "help", help="biz_reg", required=True, width=160),
    F("biz_unit_kind", "사업단위구분", "code", major="1023", required=True, width=90),
    F("is_factory", "생산여부", "check", width=70),
    F("address", "주소", width=240),
    F("sort_order", "순서", "int", width=50),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWSYBizUnit")
class BizUnitScreen(Screen):
    name = "사업단위등록"
    kind = "입력"
    cond = [F("acc_unit_seq", "회계단위", "help", help="acc_unit"), F("biz_unit_name", "사업단위명")]
    change_log = ChangeLog(tables=["da_biz_unit"], key="biz_unit_seq")
    sheets = [Sheet(id="sheet1", label="사업단위", key=["biz_unit_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(DaBizUnit).order_by(DaBizUnit.sort_order, DaBizUnit.biz_unit_cd)
        if cond.get("acc_unit_seq"):
            q = q.where(DaBizUnit.acc_unit_seq == cond["acc_unit_seq"])
        if cond.get("biz_unit_name"):
            q = q.where(DaBizUnit.biz_unit_name.contains(cond["biz_unit_name"]))
        rows = [{c.name: getattr(b, c.name) for c in COLS} for b in s.scalars(q)]
        fill_help(s, rows, "acc_unit_seq", "acc_unit")
        fill_help(s, rows, "biz_reg_seq", "biz_reg")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen: set[str] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            cd = (row.get("biz_unit_cd") or "").strip()
            if row.get("_state") == "A" and cd:
                if s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.biz_unit_cd == cd)).first() or cd in seen:
                    errs.add("sheet1", i, "biz_unit_cd", f"사업단위코드 {cd}가 이미 있습니다.")
                seen.add(cd)
            if row.get("acc_unit_seq") and s.get(DaAccUnit, int(row["acc_unit_seq"])) is None:
                errs.add("sheet1", i, "acc_unit_seq", "없는 회계단위입니다.")
            if row.get("biz_reg_seq") and s.get(DaBizReg, int(row["biz_reg_seq"])) is None:
                errs.add("sheet1", i, "biz_reg_seq", "없는 사업자입니다.")
            if row.get("_state") == "U" and row.get("biz_unit_seq"):
                cur = s.get(DaBizUnit, int(row["biz_unit_seq"]))
                if cur is not None and row.get("acc_unit_seq") and int(row["acc_unit_seq"]) != cur.acc_unit_seq:
                    used = biz_unit_has_documents(s, cur.biz_unit_seq) or in_use_reason(s, "da_biz_unit", cur.biz_unit_seq)
                    if used:
                        errs.add("sheet1", i, "acc_unit_seq",
                                 f"사업단위 {cur.biz_unit_cd}에 문서({used})가 있어 회계단위를 바꿀 수 없습니다.")

        def before_delete(b: DaBizUnit, i: int) -> None:
            for model, label in ((DaDept, "부서"), (HrEmp, "사원"), (HrOrder, "인사발령")):
                if s.scalars(select(model).where(model.biz_unit_seq == b.biz_unit_seq).limit(1)).first() is not None:
                    raise Conflict(f"사업단위 {b.biz_unit_cd}는 {label}가 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")
            used = biz_unit_has_documents(s, b.biz_unit_seq) or in_use_reason(s, "da_biz_unit", b.biz_unit_seq)
            if used:
                raise Conflict(f"사업단위 {b.biz_unit_cd}는 문서({used})가 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")

        saved = save_rows(s, DaBizUnit, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["biz_unit_seq"],
                          validate=validate, before_delete=before_delete)
        s.flush()
        for b in saved:
            push_biz_unit(s, b)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
