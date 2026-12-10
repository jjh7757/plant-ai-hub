"""자동전표환경설정 (ERP 05 5.14절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보.

머리 없이 시트 하나. 조회조건 `회계단위*`와 `전표유형`(빈칸 = 공통)이 고른 범위의 설정 행을 보여 주고, 새 행은 그 범위에 붙는다
(시트의 숨은 칸 `acc_unit_seq`·`slip_type_seq`가 조회조건 값을 기본값으로 받는다).

설정구분(`constants.CFG_KINDS`): 비용계정·부가세계정 코드도움 범위(여러 행), 부가세율, 기본 상대계정(여러 행, 앞 순서가 기본), 채권계정, 채무계정,
선수금계정, 진행매출 채권계정, 세금계산서 전표번호 생성 여부. 자동전표 처리의 `get_cfg_acct`가 읽는다(전표유형별 행이 있으면 그것, 없으면 공통).

규칙(설계서에 규칙이 없어 처리가 읽는 뜻에 맞춰 정했다 [자체])
- 계정을 가리키는 설정구분은 계정과목이 필수이고 값은 비운다(기본 상대계정·범위 포함). 부가세율은 0~100의 값, 전표번호 생성 여부는 `예`·`아니오`이고 계정과목은 비운다.
- 한 범위(회계단위·전표유형)에서 채권계정·채무계정·선수금계정·진행매출 채권계정·부가세율·전표번호 생성 여부는 한 행뿐이다.
  범위·기본 상대계정은 여러 행이지만 같은 계정을 두 번 넣을 수 없다.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from plant_common.errors import Errors, FieldError, Invalid
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaAccUnit
from .. import constants as C
from .. import master_services as ms
from ..models import AcAccount, AcAutoSlipCfg, AcSlipType

COLS = [
    F("cfg_seq", "설정", "int", hidden=True),
    F("acc_unit_seq", "회계단위", "int", hidden=True, key_edit=True, default="@cond.acc_unit_seq"),
    F("slip_type_seq", "전표유형", "int", hidden=True, key_edit=True, default="@cond.slip_type_seq"),
    F("cfg_kind", "설정구분", "select", required=True, width=200, options=ms.options(C.CFG_KINDS)),
    F("acct_seq", "계정과목", "help", help="account", width=160),
    F("cfg_value", "값", width=120),
    F("remark", "비고", width=240),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWACAutoSlipCfg")
class AutoSlipCfgScreen(Screen):
    name = "자동전표환경설정"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
            F("slip_type_seq", "전표유형", "help", help="ac_slip_type")]
    sheets = [Sheet(id="sheet1", label="설정", key=["cfg_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["ac_auto_slip_cfg"], key="cfg_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(AcAutoSlipCfg).where(AcAutoSlipCfg.acc_unit_seq == cond["acc_unit_seq"]).order_by(AcAutoSlipCfg.cfg_seq)
        if cond.get("slip_type_seq"):
            q = q.where(AcAutoSlipCfg.slip_type_seq == cond["slip_type_seq"])
        else:
            q = q.where(AcAutoSlipCfg.slip_type_seq.is_(None))
        rows = [{f.name: getattr(c, f.name) for f in COLS} for c in s.scalars(q)]
        fill_help(s, rows, "acct_seq", "account")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])

        def validate(row: dict, i: int, errs: Errors) -> None:
            cur = s.get(AcAutoSlipCfg, row.get("cfg_seq")) if row.get("_state") == "U" else None
            if cur is None:
                if s.get(DaAccUnit, row.get("acc_unit_seq")) is None:
                    errs.add("sheet1", i, "acc_unit_seq", "회계단위를 조회조건에서 고르십시오.")
                if row.get("slip_type_seq") and s.get(AcSlipType, row.get("slip_type_seq")) is None:
                    errs.add("sheet1", i, "slip_type_seq", "없는 전표유형입니다.")
            kind, acct, val = row.get("cfg_kind"), row.get("acct_seq"), (row.get("cfg_value") or "").strip()
            if kind not in C.CFG_KINDS:
                errs.add("sheet1", i, "cfg_kind", "설정구분을 목록에서 고르십시오.")
            elif kind in ms.CFG_ACCT_KINDS:
                a = s.get(AcAccount, acct) if acct else None
                if a is None:
                    errs.add("sheet1", i, "acct_seq", f"{C.CFG_KINDS[kind]}은(는) 계정과목이 필수입니다.")
                elif not a.use_yn:
                    errs.add("sheet1", i, "acct_seq", f"계정 {a.acct_name}은 사용 중지 상태입니다.")
                if val:
                    errs.add("sheet1", i, "cfg_value", f"{C.CFG_KINDS[kind]}은(는) 값을 비웁니다.")
            else:
                if acct:
                    errs.add("sheet1", i, "acct_seq", f"{C.CFG_KINDS[kind]}은(는) 계정과목을 비웁니다.")
                if kind == "VAT_RATE":
                    try:
                        ok = Decimal(val) >= 0 and Decimal(val) <= 100
                    except InvalidOperation:
                        ok = False
                    if not ok:
                        errs.add("sheet1", i, "cfg_value", "부가세율은 0 이상 100 이하의 숫자입니다.")
                elif kind == "SLIP_NO_GEN" and val not in ("예", "아니오"):
                    errs.add("sheet1", i, "cfg_value", "값은 예 또는 아니오입니다.")
            row["cfg_value"] = val or None

        saved = save_rows(s, AcAutoSlipCfg, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["cfg_seq"], validate=validate)
        scopes = {(c.acc_unit_seq, c.slip_type_seq) for c in saved}
        errs: list[FieldError] = []
        for unit, stype in scopes:
            q = select(AcAutoSlipCfg).where(AcAutoSlipCfg.acc_unit_seq == unit)
            q = q.where(AcAutoSlipCfg.slip_type_seq == stype) if stype else q.where(AcAutoSlipCfg.slip_type_seq.is_(None))
            idx = next((i for i, r in enumerate(rows) if r.get("_state") in ("A", "U")), None)
            count: dict[str, int] = {}
            accts: dict[tuple, int] = {}
            for c in s.scalars(q):
                count[c.cfg_kind] = count.get(c.cfg_kind, 0) + 1
                if c.cfg_kind in ms.CFG_MULTI_KINDS:
                    k = (c.cfg_kind, c.acct_seq)
                    accts[k] = accts.get(k, 0) + 1
            for kind, n in count.items():
                if kind not in ms.CFG_MULTI_KINDS and n > 1:
                    errs.append(FieldError("sheet1", idx, "cfg_kind", f"{C.CFG_KINDS.get(kind, kind)}은(는) 한 행뿐입니다."))
            for (kind, _acct), n in accts.items():
                if n > 1:
                    errs.append(FieldError("sheet1", idx, "acct_seq", f"{C.CFG_KINDS.get(kind, kind)}에 같은 계정을 두 번 넣을 수 없습니다."))
        if errs:
            raise Invalid(errs[0].message, errs)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
