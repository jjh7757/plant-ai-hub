"""회계월마감 (ERP 05 5.20절, 4.5절 월마감 순서, 7.5절) — 프로세스 메뉴 `ACC-001` [결산] 회계결산.

- 조회조건: 회계단위*, 회계연도*. 시트(12행, 한 행이 한 달): 연월, 전표입력마감·전표승인마감·회계SuperUser마감(각각 체크·일시·처리자),
  미승인전표 수, 결재중전표 수, 원가마감여부(06 프로젝트 제조원가마감, 회색).
- 머리(읽기 전용): 환경설정 `AC_SUPER_EDIT`(회계SuperUser가 회계SuperUser 월마감 전까지 마감취소 없이 전표를 고칠 수 있는가, ④).
  값은 환경설정 화면에서 바꾸고 전표 처리(`slip_services.is_super`)가 읽는다.
- 버튼 [마감처리] [마감취소]: 고른 달(여럿 가능)에 마감 단계(전표입력·전표승인·회계SuperUser)를 적용한다. Action권한 `AC.MONTHCLOSE`,
  회계SuperUser 단계는 `AC.SUPERCLOSE`도 서버가 본다. 순서(① 입력 → 승인 → SuperUser, 취소는 역순)·② 미승인/결재중 0건·
  ③ 제조원가마감 선행은 `close_services`가 지킨다. Jump [시산표조회].
"""

from __future__ import annotations

from plant_common.errors import Forbidden, Invalid
from plant_common.settings import env_bool
from plant_common.screen import Action, F, Head, Jump, Option, Screen, ScreenContext, Sheet, screen

from ...sy.services import action_allowed
from .. import close_services as cs
from .. import slip_services as ss

COLS = [
    F("yyyymm", "연월", "yyyymm", readonly=True, width=80),
    F("input_closed", "전표입력마감", "check", readonly=True, width=80),
    F("input_closed_at", "전표입력 마감일시", "datetime", readonly=True, width=140),
    F("input_closed_by_nm", "전표입력 처리자", readonly=True, width=90),
    F("approve_closed", "전표승인마감", "check", readonly=True, width=80),
    F("approve_closed_at", "전표승인 마감일시", "datetime", readonly=True, width=140),
    F("approve_closed_by_nm", "전표승인 처리자", readonly=True, width=90),
    F("super_closed", "회계SuperUser마감", "check", readonly=True, width=100),
    F("super_closed_at", "SuperUser 마감일시", "datetime", readonly=True, width=140),
    F("super_closed_by_nm", "SuperUser 처리자", readonly=True, width=90),
    F("unapproved_cnt", "미승인전표 수", "int", readonly=True, width=90),
    F("in_appr_cnt", "결재중전표 수", "int", readonly=True, width=90),
    F("cost_closed", "원가마감여부", "check", readonly=True, width=80),
    F("acc_unit_seq", "회계단위", "int", hidden=True),
]


@screen("FrmWACMonthClose")
class MonthCloseScreen(Screen):
    name = "회계월마감"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("year", "회계연도", "int", required=True),
    ]
    head = Head(key=["acc_unit_seq"], fields=[
        F("acc_unit_seq", "회계단위", "int", hidden=True),
        F("super_edit", "회계SuperUser 마감 뒤 수정 허용(AC_SUPER_EDIT)", "check", readonly=True),
    ])
    actions = [
        Action(id="close", label="마감처리", need="rw", scope="rows", ask="고른 달을 마감하시겠습니까?", action_cd="AC.MONTHCLOSE",
               params=[F("stage", "마감단계", "select", required=True, options=[Option(value=k, label=v) for k, v in cs.STAGES.items()])]),
        Action(id="cancel", label="마감취소", need="rw", scope="rows", ask="고른 달의 마감을 취소하시겠습니까?", action_cd="AC.MONTHCLOSE",
               params=[F("stage", "마감단계", "select", required=True, options=[Option(value=k, label=v) for k, v in cs.STAGES.items()])]),
    ]
    jumps = [Jump(id="to_trial", label="시산표조회", target="FrmWACTrialBal", from_="months")]
    sheets = [Sheet(id="months", label="월별 마감", key=["yyyymm"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        acc = int(cond["acc_unit_seq"])
        rows = cs.month_rows(s, acc, int(cond["year"]))
        for r in rows:
            for st in cs.STAGE_ORDER:
                r[f"{st}_closed_by_nm"] = ss.user_name(s, r[f"{st}_closed_by"])
        head = {"acc_unit_seq": acc, "super_edit": env_bool("AC_SUPER_EDIT", True, session=s)}
        return {"head": head, "sheets": {"months": {"rows": rows}}}

    def _targets(self, rows: list[dict], params: dict) -> tuple[int, list[str], str]:
        picked = sorted({r.get("yyyymm") for r in rows if r.get("yyyymm")})
        accs = {r.get("acc_unit_seq") for r in rows if r.get("acc_unit_seq")}
        if not picked or len(accs) != 1:
            raise Invalid("마감할 달의 행을 고르십시오.")
        return int(accs.pop()), picked, params["stage"]

    def _need_super(self, ctx: ScreenContext, stage: str) -> None:
        if stage == "super" and not action_allowed(ctx.session, ctx.user, "AC.SUPERCLOSE"):
            raise Forbidden("회계SuperUser 월마감·마감취소 권한(AC.SUPERCLOSE)이 없습니다.")

    def action_close(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, months, stage = self._targets(rows, params)
        self._need_super(ctx, stage)
        for ym in months:  # 앞 달부터. 하나라도 막히면 예외로 전체를 되돌린다
            cs.close_month(ctx.session, acc, ym, stage, user_seq=ctx.user.user_seq)
        return {"message": f"{', '.join(months)} {cs.STAGES[stage]}를 했습니다."}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, months, stage = self._targets(rows, params)
        self._need_super(ctx, stage)
        for ym in reversed(months):
            cs.cancel_month(ctx.session, acc, ym, stage)
        return {"message": f"{', '.join(months)} {cs.STAGES[stage]}를 취소했습니다."}

    def jump_to_trial(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("yyyymm") or not r.get("acc_unit_seq"):
            raise Invalid("달의 행을 고르십시오.")
        return {"program_id": "FrmWACTrialBal", "cond": {"acc_unit_seq": int(r["acc_unit_seq"]), "ym_from": r["yyyymm"], "ym_to": r["yyyymm"],
                                                          "approved": "ALL"}}
