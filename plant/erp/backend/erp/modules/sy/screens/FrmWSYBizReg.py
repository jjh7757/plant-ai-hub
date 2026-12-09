"""사업자정보 (ERP 01 5.2절) — 시트만 있는 입력 화면.

- 조회조건: 사업자명, 사업자번호. 시트: 사업자명★, 사업자번호★, 종사업장번호, 대표자★, 업태, 종목, 주소, 전화, 주사업장여부, 사용여부.
- 규칙: 사업자번호는 숫자 10자리이고 검증번호를 확인한다. 주사업장은 법인에 하나다(저장 뒤 정확히 하나).
  사업단위·부서·회계단위가 쓰는 사업자는 지울 수 없다(사용여부만 끈다).
- 설계서 6.1절은 사업자번호를 "유일"이라 적었지만 테이블의 유일 키는 (사업자번호, 종사업장번호)다. 종사업장번호만 다른
  같은 사업자번호는 허용하고 같은 조합만 막는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Screen, ScreenContext, Sheet, save_rows, screen

# 거래처등록 견본이 가진 검증번호 계산을 그대로 쓴다(같은 사업자등록번호 규칙).
from ...da.screens.FrmWDACust import valid_biz_reg_no
from ...da.models import DaAccUnit, DaBizReg, DaBizUnit, DaDept

COLS = [
    F("biz_reg_seq", "사업자", "int", hidden=True),
    F("biz_reg_name", "사업자명", required=True, width=160),
    F("biz_reg_no", "사업자번호", required=True, width=110),
    F("sub_biz_no", "종사업장번호", width=80),
    F("ceo_name", "대표자", required=True, width=90),
    F("biz_type", "업태", width=100),
    F("biz_item", "종목", width=100),
    F("address", "주소", width=240),
    F("tel", "전화", width=110),
    F("is_main", "주사업장여부", "check", width=80),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWSYBizReg")
class BizRegScreen(Screen):
    name = "사업자정보"
    kind = "입력"
    cond = [F("biz_reg_name", "사업자명"), F("biz_reg_no", "사업자번호")]
    sheets = [Sheet(id="sheet1", label="사업자", key=["biz_reg_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(DaBizReg).order_by(DaBizReg.biz_reg_no, DaBizReg.sub_biz_no)
        if cond.get("biz_reg_name"):
            q = q.where(DaBizReg.biz_reg_name.contains(cond["biz_reg_name"]))
        if cond.get("biz_reg_no"):
            q = q.where(DaBizReg.biz_reg_no.contains(cond["biz_reg_no"].replace("-", "")))
        rows = [{c.name: getattr(b, c.name) for c in COLS} for b in ctx.session.scalars(q)]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen: dict[tuple, int] = {}

        def validate(row: dict, i: int, errs: Errors) -> None:
            no = (row.get("biz_reg_no") or "").replace("-", "").strip()
            row["biz_reg_no"] = no
            sub = (row.get("sub_biz_no") or "").strip() or None
            row["sub_biz_no"] = sub
            if no and not valid_biz_reg_no(no):
                errs.add("sheet1", i, "biz_reg_no", "사업자번호는 검증번호가 맞는 숫자 10자리여야 합니다.")
                return
            if not no:
                return
            q = select(DaBizReg.biz_reg_seq).where(DaBizReg.biz_reg_no == no)
            q = q.where(DaBizReg.sub_biz_no.is_(None)) if sub is None else q.where(DaBizReg.sub_biz_no == sub)
            if row.get("biz_reg_seq"):
                q = q.where(DaBizReg.biz_reg_seq != row["biz_reg_seq"])
            if s.scalars(q.limit(1)).first() is not None or (no, sub) in seen:
                errs.add("sheet1", i, "biz_reg_no", f"사업자번호 {no}가 이미 있습니다.")
            seen[(no, sub)] = i

        def before_delete(b: DaBizReg, i: int) -> None:
            for model, label in ((DaBizUnit, "사업단위"), (DaDept, "부서"), (DaAccUnit, "회계단위")):
                if s.scalars(select(model).where(model.biz_reg_seq == b.biz_reg_seq).limit(1)).first() is not None:
                    raise Conflict(f"사업자 {b.biz_reg_name}는 {label}가 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")

        saved = save_rows(s, DaBizReg, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["biz_reg_seq"],
                          validate=validate, before_delete=before_delete)
        if rows:
            total = s.scalar(select(func.count()).select_from(DaBizReg))
            mains = s.scalar(select(func.count()).select_from(DaBizReg).where(DaBizReg.is_main == True))  # noqa: E712
            if total and mains != 1:
                e = Errors()
                e.add("sheet1", None, "is_main", "주사업장은 법인에 하나여야 합니다.")
                e.raise_if_any()
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
