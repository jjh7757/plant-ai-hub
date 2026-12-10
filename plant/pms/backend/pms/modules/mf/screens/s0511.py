"""05-11 조달·납기(프로젝트 안) (설계서 05 5.11절, 8.1·8.3절) — 프로젝트 센터 > 조달·납기(`PIN13`). PM이 Catch-Up Plan을 세울 때 보는 화면이다(03의 지연 관리 원인 탭과 Catch-Up Plan 창의
`조달·납기 보기` 링크가 이 화면으로 온다). 프로젝트 화면이라 조건 `pjt_seq`가 필수이고 처리 첫 줄에서 그 프로젝트의 `MF_VIEW`를 판정한다(협력업체는 못 본다, 01 8.5절).

- 머리(요약 줄): 호기 수 · 납품 완료 호기 · 가장 가까운 납품예정일(D-n) · 납기 주의·위험 호기 · 경고 자재 수 · 미결 NCR 수. 값은 05 처리(`unit_due_status`·`mat_summary`·`open_ncr_count`)다.
- 탭 `조달 현황`: 05-07을 이 프로젝트로 고정한 표(시트 `mats`, 조건·배지·`작업 연결`·`연결 풀기`·`경고 확인`·줄 두 번 누름 05-08이 05-07과 같다).
- 탭 `납기·출하`: 05-09 타임라인 자료(시트 `timeline`, 프로젝트의 모든 호기. 모양은 `s0509.py` 머리 주석) + 05-10의 `호기별 출하`(시트 `units`)·`납품품목`(시트 `deliv`) 표.
  기간·기준 납기·카드(`card`)는 05-10과 같다. 이 화면에는 카드 숫자(준수율)가 없다.
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, Option, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import codehelps  # noqa: F401
from .. import due, due_view as dv, services as mf
from ..mat_view import COND as MAT_COND
from ..mat_view import MatActionsMixin, mat_list
from ..mat_view import actions as mat_actions
from ..mat_view import sheet as mat_sheet
from .s0507 import MatStatusScreen
from .s0509 import TIMELINE_COLS
from .s0510 import DELIV_COLS, UNIT_COLS, board

HEAD = [
    F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트", readonly=True), F("unit_cnt", "호기 수", "int", readonly=True),
    F("shipped_cnt", "납품 완료 호기", "int", readonly=True), F("next_due_text", "가장 가까운 납품예정일", readonly=True),
    F("next_due_days", "D-n", "int", readonly=True, hidden=True), F("caution_cnt", "납기 주의 호기", "int", readonly=True), F("risk_cnt", "납기 위험 호기", "int", readonly=True),
    F("delay_cnt", "납기 지연 호기", "int", readonly=True), F("mat_alert_cnt", "경고 자재 수", "int", readonly=True), F("ncr_cnt", "미결 NCR 수", "int", readonly=True),
]


def _sheet(sid, label, key, cols, **kw):
    return Sheet(id=sid, label=label, key=[key] if key else [], columns=cols, editable=False, row_add=False, row_delete=False, **kw)


def summary(s, pjt_seq: int) -> dict:
    """머리의 요약 줄."""
    from ..common import project_of

    p = project_of(s, pjt_seq)
    st = due.unit_due_status(s, pjt_seqs=[pjt_seq])
    units = st["units"]
    pr = st["projects"][0] if st["projects"] else {"caution_cnt": 0, "risk_cnt": 0, "delay_cnt": 0}
    today = clock.today()
    nxt = min((u["due_date"] for u in units if u["ship_status"] != "Y" and u["due_date"]), default=None)
    days = (nxt - today).days if nxt else None
    return {"pjt_seq": pjt_seq, "pjt_name": p.pjt_name if p else None, "unit_cnt": len(units), "shipped_cnt": sum(1 for u in units if u["ship_status"] == "Y"),
            "next_due_text": (f"{nxt.isoformat()} (D{'-' if days >= 0 else '+'}{abs(days)})" if nxt else "—"), "next_due_days": days,
            "caution_cnt": pr["caution_cnt"], "risk_cnt": pr["risk_cnt"], "delay_cnt": pr["delay_cnt"], "mat_alert_cnt": mf.mat_summary(s, pjt_seq=pjt_seq)["alert_cnt"],
            "ncr_cnt": mf.open_ncr_count(s, pjt_seq=pjt_seq)["total"]}


@screen("05-11")
class ProcurementDeliveryScreen(MatActionsMixin, PmsScreen):
    module = "mf"
    menu_cd = "PIN13"
    in_menu = True
    name = "조달·납기"
    kind = "처리"
    buttons = ["query"]
    badges = MatStatusScreen.badges
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), *[f for f in MAT_COND if f.name != "pjt_seq"],
            F("base_from", "기준 기간", "date"), F("base_to", "기준 기간", "date"),
            F("due_base", "기준 납기", "select", options=[Option(value="현재", label="현재"), Option(value="최초", label="최초")]),
            F("card", "카드", hidden=True), F("judge_cd", "납기 판정", "code", major="5008")]
    head = Head(key=["pjt_seq"], fields=HEAD)
    tabs = [Tab(id="t1", label="조달 현황", blocks=["mats"]), Tab(id="t2", label="납기·출하", blocks=["timeline", "units", "deliv"])]
    jumps = [Jump(id="open_mat", label="자재 상세", target="05-08", from_="mats"), Jump(id="open_unit", label="호기 상세", target="05-02", from_="units"),
             Jump(id="open_task", label="작업 상세", target="02-07", from_="timeline")]
    actions = mat_actions()
    sheets = [mat_sheet("mats", dblclick_jump="open_mat"), _sheet("timeline", "타임라인", None, TIMELINE_COLS), _sheet("units", "호기별 출하", "unit_seq", UNIT_COLS, dblclick_jump="open_unit"),
              _sheet("deliv", "납품품목", "deliv_seq", DELIV_COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt = (key or {}).get("pjt_seq") or cond.get("pjt_seq")
        if not pjt:
            raise Invalid("프로젝트를 고르십시오.")
        pjt = int(pjt)
        self.require_project(ctx, pjt, "MF_VIEW")
        cond = {**cond, "pjt_seq": pjt}
        rows, badges = mat_list(s, ctx.user.user_seq, cond)
        b = board(s, ctx.user.user_seq, cond)
        return {"head": summary(s, pjt), "badges": badges,
                "sheets": {"mats": {"rows": rows}, "timeline": {"rows": dv.timeline_rows(s, b["all"])}, "units": {"rows": b["units"]},
                           "deliv": {"rows": dv.deliv_rows(s, b["pids"], b["unit_seqs"])}}}

    def jump_open_unit(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("unit_seq"):
            raise Invalid("호기 줄을 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "MF_VIEW")
        return {"program_id": "05-02", "key": {"unit_seq": rows[0]["unit_seq"]}}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업 막대를 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "MF_VIEW")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"]}}
