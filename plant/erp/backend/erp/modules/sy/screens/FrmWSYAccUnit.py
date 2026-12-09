"""회계단위및전표관리단위 (ERP 01 5.3절) — 왼쪽 회계단위 목록 + 오른쪽 전표관리단위(규격 2.5절).

- 왼쪽 시트 `acc`(select_query): 회계단위코드★, 회계단위명★, 대표사업자★(코드도움), 순서, 사용여부.
  행을 고르면 그 회계단위의 전표관리단위(오른쪽 시트 `slip`)가 열린다. 설계서는 "더블클릭"이라 적었으나 규격의
  `select_query`는 행을 고를 때 다시 조회하는 방식이라 그것을 쓴다.
- 오른쪽 시트: 전표관리단위명★, 순서, 사용여부. 전표관리단위는 회계단위 하나에 하나(1:1, 3.1절)다.
- 오른쪽 저장에는 머리(숨은 키 `acc_unit_seq`, 없으면 `acc_unit_cd`)가 어느 회계단위인지 알려 준다. 새 회계단위의 전표관리단위는
  회계단위를 먼저 저장한 뒤 만든다(그때는 `acc_unit_cd`로 찾는다).
- 규칙: 사업단위나 전표가 쓰는 회계단위·전표관리단위는 지울 수 없고 사용여부만 끈다(전표는 05가 `register_in_use_check`로 단다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaAccUnit, DaBizReg, DaBizUnit, DaSlipUnit
from ...da.services import in_use_reason

ACC_COLS = [
    F("acc_unit_seq", "회계단위", "int", hidden=True),
    F("acc_unit_cd", "회계단위코드", required=True, key_edit=True, width=90),
    F("acc_unit_name", "회계단위명", required=True, width=140),
    F("biz_reg_seq", "대표사업자", "help", help="biz_reg", required=True, width=160),
    F("sort_order", "순서", "int", width=50),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
SLIP_COLS = [
    F("slip_unit_seq", "전표관리단위", "int", hidden=True),
    F("acc_unit_seq", "회계단위", "int", hidden=True, readonly=True),
    F("slip_unit_name", "전표관리단위명", required=True, width=160),
    F("sort_order", "순서", "int", width=50),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWSYAccUnit")
class AccUnitScreen(Screen):
    name = "회계단위및전표관리단위"
    kind = "입력"
    layout = Layout(left=["acc"], left_width=420)
    head = Head(key=["acc_unit_seq"], fields=[
        F("acc_unit_seq", "회계단위", "int", hidden=True),
        F("acc_unit_cd", "회계단위코드", readonly=True),
        F("acc_unit_name", "회계단위명", readonly=True),
    ])
    sheets = [
        Sheet(id="acc", label="회계단위", key=["acc_unit_seq"], columns=ACC_COLS, select_query=True),
        Sheet(id="slip", label="전표관리단위", key=["slip_unit_seq"], columns=SLIP_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            rows = [{c.name: getattr(a, c.name) for c in ACC_COLS}
                    for a in s.scalars(select(DaAccUnit).order_by(DaAccUnit.sort_order, DaAccUnit.acc_unit_cd))]
            fill_help(s, rows, "biz_reg_seq", "biz_reg")
            return {"head": None, "sheets": {"acc": {"rows": rows}}}
        a = s.get(DaAccUnit, int(key["acc_unit_seq"]))
        if a is None:
            raise NotFound("회계단위가 없습니다. 다시 조회하십시오.")
        slips = [{c.name: getattr(u, c.name) for c in SLIP_COLS}
                 for u in s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == a.acc_unit_seq))]
        head = {"acc_unit_seq": a.acc_unit_seq, "acc_unit_cd": a.acc_unit_cd, "acc_unit_name": a.acc_unit_name}
        return {"head": head, "sheets": {"slip": {"rows": slips}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        acc_rows = sheets.get("acc", [])
        slip_rows = sheets.get("slip", [])
        seen_cd: set[str] = set()

        def validate_acc(row: dict, i: int, errs: Errors) -> None:
            cd = (row.get("acc_unit_cd") or "").strip()
            if row.get("_state") == "A" and cd:
                if s.scalars(select(DaAccUnit.acc_unit_seq).where(DaAccUnit.acc_unit_cd == cd)).first() or cd in seen_cd:
                    errs.add("acc", i, "acc_unit_cd", f"회계단위코드 {cd}가 이미 있습니다.")
                seen_cd.add(cd)
            if row.get("biz_reg_seq") and s.get(DaBizReg, int(row["biz_reg_seq"])) is None:
                errs.add("acc", i, "biz_reg_seq", "없는 사업자입니다.")

        def before_delete_acc(a: DaAccUnit, i: int) -> None:
            if s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == a.acc_unit_seq).limit(1)).first():
                raise Conflict(f"회계단위 {a.acc_unit_name}는 사업단위가 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")
            reason = in_use_reason(s, "da_acc_unit", a.acc_unit_seq)
            if reason:
                raise Conflict(f"회계단위 {a.acc_unit_name}는 지울 수 없습니다: {reason}. 사용여부를 끄십시오.")
            for u in s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == a.acc_unit_seq)):
                r = in_use_reason(s, "da_slip_unit", u.slip_unit_seq)
                if r:
                    raise Conflict(f"전표관리단위 {u.slip_unit_name}는 지울 수 없습니다: {r}. 사용여부를 끄십시오.")
                s.delete(u)
            s.flush()

        saved_acc = save_rows(s, DaAccUnit, acc_rows, parent={}, fields=ACC_COLS, block="acc", serl=None,
                              key=["acc_unit_seq"], validate=validate_acc, before_delete=before_delete_acc)
        n_slip = 0
        if slip_rows:
            head = head or {}
            parent = None
            if head.get("acc_unit_seq"):
                parent = s.get(DaAccUnit, int(head["acc_unit_seq"]))
            elif head.get("acc_unit_cd"):
                parent = s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == head["acc_unit_cd"])).first()
            if parent is None:
                raise Invalid("전표관리단위를 저장하려면 왼쪽에서 회계단위를 고르십시오(새 회계단위는 먼저 저장합니다).")
            adds = []

            def validate_slip(row: dict, i: int, errs: Errors) -> None:
                if row.get("_state") == "A":
                    adds.append(i)
                    exists = s.scalars(select(DaSlipUnit.slip_unit_seq).where(DaSlipUnit.acc_unit_seq == parent.acc_unit_seq)).first()
                    if exists or len(adds) > 1:
                        errs.add("slip", i, "slip_unit_name", "회계단위 하나에 전표관리단위는 하나만 둘 수 있습니다.")

            def before_delete_slip(u: DaSlipUnit, i: int) -> None:
                r = in_use_reason(s, "da_slip_unit", u.slip_unit_seq)
                if r:
                    raise Conflict(f"전표관리단위 {u.slip_unit_name}는 지울 수 없습니다: {r}. 사용여부를 끄십시오.")

            n_slip = len(save_rows(s, DaSlipUnit, slip_rows, parent={"acc_unit_seq": parent.acc_unit_seq}, fields=SLIP_COLS,
                                   block="slip", serl=None, key=["slip_unit_seq"], validate=validate_slip,
                                   before_delete=before_delete_slip))
        key = {"acc_unit_seq": saved_acc[0].acc_unit_seq} if len(saved_acc) == 1 else None
        return {"key": key, "message": f"저장했습니다(회계단위 {len(saved_acc)}건, 전표관리단위 {n_slip}건)."}
