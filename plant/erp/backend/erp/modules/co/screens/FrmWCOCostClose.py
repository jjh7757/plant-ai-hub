"""프로젝트제조원가마감 (ERP 06 5.15절, 7.11절, 6.22절) — 프로세스 메뉴 `COS-002`, 처리 화면. 처리 본문은 `cost_close_services.py`.

- 조회조건: 회계단위*, 연도*.
- 시트(월마다 한 행): 원가연월, 결산 실행 상태, 결산 후 데이터 체크 결과, 재무/원가 차이금액, 마감여부, 마감일시, 처리자.
  결산 후 데이터 체크 결과와 차이금액은 조회 때 계산한다(마감된 달의 차이금액은 마감 시점 값 `co_close.diff_amt`).
- [마감]·[마감취소]: 시트에서 고른 달(한 달). Action권한 `CO.MONTHCLOSE`(8절: 원가 책임자). 규칙은 `cost_close_services`의 docstring.
"""

from __future__ import annotations

from plant_common.errors import Errors, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from .. import close_engine as ce
from .. import cost_close_services as ccs
from .FrmWCOPjtClose import worker_names

COLS = [
    F("acc_unit_seq", "회계단위", "int", hidden=True),
    F("yyyymm", "원가연월", "yyyymm", readonly=True, width=90),
    F("run_status", "결산 실행 상태", readonly=True, width=110),
    F("check_result", "결산 후 데이터 체크 결과", readonly=True, width=170),
    F("diff_amt", "재무/원가 차이금액", "amount", amount=True, readonly=True),
    F("is_closed", "마감여부", "check", readonly=True, width=70),
    F("closed_at", "마감일시", "datetime", readonly=True, width=150),
    F("worker_nm", "처리자", readonly=True, width=110),
]


@screen("FrmWCOCostClose")
class CostCloseScreen(Screen):
    name = "프로젝트제조원가마감"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("year", "연도", "int", required=True),
    ]
    actions = [
        Action(id="close", label="마감", need="rw", scope="rows", action_cd="CO.MONTHCLOSE",
               ask="고른 달의 프로젝트 제조원가를 마감합니다. 마감하면 결산처리·배부방법·결산 전표를 고칠 수 없습니다. 계속하시겠습니까?"),
        Action(id="reopen", label="마감취소", need="rw", scope="rows", action_cd="CO.MONTHCLOSE", ask="고른 달의 마감을 취소하시겠습니까?"),
    ]
    sheets = [Sheet(id="months", label="월별 마감", key=["acc_unit_seq", "yyyymm"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        errs = Errors()
        required_errors(self.cond, cond, "cond", None, errs)
        errs.raise_if_any()
        year = int(cond["year"])
        if not 2000 <= year <= 2999:
            raise Invalid("연도는 네 자리입니다.")
        rows = ccs.month_rows(ctx.session, int(cond["acc_unit_seq"]), year)
        for r in rows:
            r["worker_seq"] = r.pop("closed_by")
        worker_names(ctx.session, rows)
        return {"head": None, "sheets": {"months": {"rows": rows}}}

    @staticmethod
    def _picked(rows: list[dict] | None) -> tuple[int, str]:
        r = (rows or [None])[0]
        if not r or not r.get("yyyymm") or not r.get("acc_unit_seq"):
            raise Invalid("마감할 달을 하나 고르십시오.")
        if len(rows) > 1:
            raise Invalid("한 번에 한 달만 마감·마감취소합니다.")
        return int(r["acc_unit_seq"]), ce.check_month(str(r["yyyymm"]))

    def action_close(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._picked(rows)
        return {"message": ccs.close_month(ctx.session, acc, ym, ctx.user.user_seq)["message"]}

    def action_reopen(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._picked(rows)
        return {"message": ccs.reopen_month(ctx.session, acc, ym, ctx.user.user_seq)["message"]}
