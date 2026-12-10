"""결산데이터체크조회 (ERP 06 5.17절, 7.10절) — 프로세스 메뉴 `COS-002`, 조회 화면. 결산 단계 1-1)·4-1)의 조회화면이다.

- 조회조건: 회계단위*, 원가연월*, 체크구분(결산 전·결산 후).
- 시트: 체크항목, 결과(정상·경고·오류), 건수, 금액 차이, 내용. 행을 두 번 누르면 원인 화면으로 Jump한다(그 항목에 원인 화면이 있고 건수가 있을 때).
- 체크 항목은 `check_services.register_check`로 등록된 것이고 조회 때 그때그때 계산한다(결과를 저장하지 않는다). 결산 후 항목은 둘째 묶음이 등록한다.
"""

from __future__ import annotations

import json

from plant_common.errors import Errors, Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from .. import check_services as chk
from .. import close_engine as ce

COLS = [
    F("check_name", "체크항목", readonly=True, width=300),
    F("result", "결과", readonly=True, width=70),
    F("count", "건수", "int", readonly=True, width=70),
    F("diff_amt", "금액 차이", "amount", amount=True, readonly=True),
    F("detail", "내용", readonly=True, width=420),
    F("check_code", "체크", hidden=True),
    F("level", "수준", hidden=True),
    F("jump_program", "원인 화면", hidden=True),
    F("jump_cond", "원인 화면 조건", hidden=True),
]


@screen("FrmWCOCloseCheckList")
class CloseCheckListScreen(Screen):
    name = "결산데이터체크조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True, default="this_month"),
        F("check_kind", "체크구분", "select", default=chk.PRE, options=[Option(value=chk.PRE, label=chk.PRE), Option(value=chk.POST, label=chk.POST)]),
    ]
    jumps = [Jump(id="to_cause", label="원인 화면", target="FrmWACBizClose", from_="list")]
    sheets = [Sheet(id="list", label="결산 데이터 체크", key=["check_code"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="to_cause")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        errs = Errors()
        required_errors(self.cond, cond, "cond", None, errs)
        errs.raise_if_any()
        kind = cond.get("check_kind") or chk.PRE
        if kind not in (chk.PRE, chk.POST):
            raise Invalid("체크구분은 결산 전 또는 결산 후입니다.")
        rows = chk.run_checks(ctx.session, int(cond["acc_unit_seq"]), ce.check_month(cond["yyyymm"]), kind)
        for r in rows:
            r["jump_cond"] = json.dumps(r["jump_cond"], ensure_ascii=False) if r["jump_cond"] else None
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_cause(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else None
        if not r or not r.get("jump_program"):
            raise Invalid("원인 화면이 있는 체크 항목(건수가 있는 것)을 고르십시오.")
        return {"program_id": r["jump_program"], "cond": json.loads(r["jump_cond"]) if r.get("jump_cond") else {}}
