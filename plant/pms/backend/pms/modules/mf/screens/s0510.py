"""05-10 납기·출하 관리 (설계서 05 5.10절, 7.7절, 8.1·8.2절) — 제조 > 납기·출하 관리(`MFG06`). 숫자 카드(머리) + 탭 `호기별 출하`·`납품품목`·`출하 실적`(`추이`는 2차 05-13이라 만들지 않는다).

- 숫자 카드: ① **납기 준수율**(조회 기간, `목표 85% 대비 ±n%p`) ② 납품 완료 호기 수(기간) ③ 미납품 지연 호기 수 ④ 납기 위험 호기 수 ⑤ 납기 주의 호기 수 ⑥ 이번 달 납품 예정 호기 수.
  준수율은 `otd_rate`(7.7절) 그대로라 06 대시보드와 같은 범위면 늘 같은 숫자다(규칙 ①). ②~⑥은 건수 배지로도 내려가서 누르면 아래 호기별 표가 그 조건으로 걸러진다
  (`card`: `done`·`delay`·`risk`·`caution`·`month`). 카드 값은 머리 칸이다: `otd_text`·`otd_rate`·`otd_target`·`otd_diff`·`target_cnt`·`ok_cnt`·`late_cnt`·`unshipped_late_cnt`·`done_cnt`·`delay_cnt`·`risk_cnt`·`caution_cnt`·`month_cnt`.
- 조회조건: 사업부, 프로젝트, 매출처, 기준 기간(기준 납기가 속한 기간. 비우면 최근 12개월 = 11개월 전 1일 ~ 오늘), 기준 납기(현재 / 최초, 비우면 설정 `MF_OTD_BASE`), 납기 판정.
  `호기별 출하` 표는 기준 납기가 기간 안인 호기를 보인다. 카드를 눌렀을 때는 기간과 상관없이 그 조건의 호기를 보인다(카드는 지금 상태다).
- `준수율 셈 대상` 열은 7.7절의 정의(`due.otd_units`)를 그대로 쓴다. 납품품목의 잔량 = 납품수량 − 기납품수량, 매출대상외 행도 보이되 준수율에는 쓰지 않는다(규칙 ③).
  출고취소된 출하는 `출하 실적` 탭에 `is_cancel`(빨간 줄)로 남는다(규칙 ②). 줄을 두 번 누르면 호기 상세 05-02.
- 보이는 프로젝트(`visible_projects`)만. 프로젝트를 정하면 그 프로젝트의 `MF_VIEW`를 판정한다. 엑셀은 PMS 공통 검사(01 7.4절).
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, Option, ScreenContext, Sheet, Tab, screen

from ....screenbase import Badge, PmsScreen
from ...sy.services import config
from .. import due, due_view as dv

UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트", readonly=True, width=150),
    F("pjt_no", "프로젝트번호", readonly=True, width=110), F("cust_name", "매출처", readonly=True, width=120), F("unit_text", "호기(설비)", readonly=True, width=80),
    F("erp_unit_no", "호기번호", readonly=True, width=110, hidden=True), F("orig_deliv_date", "최초 납품예정일", "date", readonly=True, width=100),
    F("deliv_plan_date", "현재 납품예정일", "date", readonly=True, width=100), F("base_due_date", "기준 납기", "date", readonly=True, width=90),
    F("fc_ship_date", "예상 출하일", "date", readonly=True, width=90), F("deliv_date", "납품일", "date", readonly=True, width=90),
    F("diff_days", "차이 일수", "int", readonly=True, width=70), F("due_judge", "납기 판정", readonly=True, width=70),
    F("counted", "준수율 셈 대상", readonly=True, width=90), F("deliv_inv_no", "거래명세서번호", readonly=True, width=120),
]
DELIV_COLS = [
    F("deliv_seq", "품목", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트", readonly=True, width=140),
    F("pjt_no", "프로젝트번호", readonly=True, width=110), F("erp_unit_no", "호기", readonly=True, width=110), F("deliv_kind_name", "납품구분", readonly=True, width=80),
    F("item_no", "품번", readonly=True, width=110), F("item_name", "품명", readonly=True, width=160), F("spec", "규격", readonly=True, width=100),
    F("qty_unit", "단위", readonly=True, width=50), F("qty", "납품수량", "qty", readonly=True, width=80), F("delivered_qty", "기납품수량", "qty", readonly=True, width=80),
    F("remain_qty", "잔량", "qty", readonly=True, width=80), F("deliv_plan_date", "납품예정일", "date", readonly=True, width=90),
    F("last_deliv_date", "마지막 납품일", "date", readonly=True, width=90), F("non_sales_yn", "매출대상외", "check", readonly=True, width=70),
]
SHIP_COLS = [
    F("ship_seq", "출하", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("is_cancel", "출고취소", "check", hidden=True),
    F("recv_at", "수신일시", "datetime", readonly=True, width=140), F("inv_no", "거래명세서번호", readonly=True, width=120), F("inv_serl", "행", "int", readonly=True, width=40),
    F("ship_kind", "구분", readonly=True, width=70), F("deliv_date", "납품일", "date", readonly=True, width=90), F("pjt_name", "프로젝트", readonly=True, width=140),
    F("pjt_no", "프로젝트번호", readonly=True, width=110), F("erp_unit_no", "호기", readonly=True, width=110), F("item_name", "납품품목", readonly=True, width=160),
    F("qty", "수량", "qty", readonly=True, width=80),
]
HEAD = [
    F("otd_text", "납기 준수율", readonly=True), F("otd_rate", "납기 준수율(%)", "rate", readonly=True, hidden=True), F("otd_target", "목표(%)", "int", readonly=True, hidden=True),
    F("otd_diff", "목표 대비(%p)", "rate", readonly=True, hidden=True), F("target_cnt", "대상 호기", "int", readonly=True, hidden=True), F("ok_cnt", "준수 호기", "int", readonly=True, hidden=True),
    F("late_cnt", "지연납품 호기", "int", readonly=True, hidden=True), F("unshipped_late_cnt", "미납품 지연 호기", "int", readonly=True, hidden=True),
    F("done_cnt", "납품 완료 호기", "int", readonly=True), F("delay_cnt", "미납품 지연 호기 수", "int", readonly=True), F("risk_cnt", "납기 위험 호기", "int", readonly=True),
    F("caution_cnt", "납기 주의 호기", "int", readonly=True), F("month_cnt", "이번 달 납품 예정 호기", "int", readonly=True),
    F("base_from", "기준 기간 시작", "date", readonly=True, hidden=True), F("base_to", "기준 기간 끝", "date", readonly=True, hidden=True),
    F("due_base", "기준 납기", readonly=True, hidden=True),
]


def _sheet(sid, label, key, cols, **kw):
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False, **kw)


def otd_text(r: dict) -> str:
    """`100.0% (목표 85% 대비 +15.0%p)` 모양. 대상이 0이면 `—`."""
    if r["rate"] is None:
        return f"— (목표 {r['target_rate']}%)"
    return f"{r['rate']:.1f}% (목표 {r['target_rate']}% 대비 {r['rate'] - r['target_rate']:+.1f}%p)"


def board(s, user_seq: int, cond: dict) -> dict:
    """05-10과 05-11이 같이 쓰는 자료: 머리 카드, 배지, 세 표. 05-11은 `cond`에 `pjt_seq`를 넣는다."""
    today = clock.today()
    df, dt = dv.default_otd_period(today)
    df, dt = cond.get("base_from") or df, cond.get("base_to") or dt
    if df > dt:
        raise Invalid("기준 기간이 거꾸로입니다.")
    which = cond.get("due_base") or str(config("MF_OTD_BASE", "현재", session=s) or "현재")
    pairs = dv.scope_units(s, user_seq, cond)
    ids = sorted({u.pjt_seq for u, _ in pairs})
    base = min(dt, today)
    rows = dv.unit_rows(s, pairs, date_from=df, date_to=dt, base_date=base, due_base=which)
    r = due.otd_rate(s, date_from=df, date_to=dt, base_date=base, pjt_seqs=ids, due_base=which)
    cnt = dv.card_counts(rows, today=today)
    in_period = [x for x in rows if x["base_due_date"] and df <= x["base_due_date"] <= dt]
    head = {"otd_text": otd_text(r), "otd_rate": r["rate"], "otd_target": r["target_rate"], "otd_diff": (round(r["rate"] - r["target_rate"], 1) if r["rate"] is not None else None),
            "target_cnt": r["target_cnt"], "ok_cnt": r["ok_cnt"], "late_cnt": r["late_cnt"], "unshipped_late_cnt": r["unshipped_late_cnt"],
            "done_cnt": sum(1 for x in in_period if x["ship_status"] == "납품"), "delay_cnt": cnt["delay"], "risk_cnt": cnt["risk"], "caution_cnt": cnt["caution"],
            "month_cnt": cnt["month"], "base_from": df, "base_to": dt, "due_base": which}
    card = cond.get("card") or ""
    open_ = [x for x in rows if x["ship_status"] == "미납품"]
    if card == "done":
        shown = [x for x in in_period if x["ship_status"] == "납품"]
    elif card in ("delay", "risk", "caution"):
        name = {"delay": "지연", "risk": "위험", "caution": "주의"}[card]
        shown = [x for x in open_ if x["due_judge"] == name]
    elif card == "month":
        shown = [x for x in open_ if x["deliv_plan_date"] and (x["deliv_plan_date"].year, x["deliv_plan_date"].month) == (today.year, today.month)]
    else:
        shown = [x for x in in_period if not cond.get("judge_cd") or x["due_judge_cd"] == cond["judge_cd"]]
    badges = {"done": head["done_cnt"], "delay": cnt["delay"], "risk": cnt["risk"], "caution": cnt["caution"], "month": cnt["month"]}
    shown_units = {x["unit_seq"] for x in shown}
    return {"head": head, "badges": badges, "units": shown, "all": rows, "pids": ids, "unit_seqs": shown_units if card or cond.get("judge_cd") else None}


@screen("05-10")
class DeliveryControlScreen(PmsScreen):
    module = "mf"
    menu_cd = "MFG06"
    in_menu = True
    name = "납기·출하 관리"
    kind = "처리"
    buttons = ["query"]
    badges = [Badge("done", "납품 완료 호기", {"card": "done", "judge_cd": ""}), Badge("delay", "미납품 지연 호기", {"card": "delay", "judge_cd": ""}),
              Badge("risk", "납기 위험 호기", {"card": "risk", "judge_cd": ""}), Badge("caution", "납기 주의 호기", {"card": "caution", "judge_cd": ""}),
              Badge("month", "이번 달 납품 예정 호기", {"card": "month", "judge_cd": ""})]
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("pjt_seq", "프로젝트", "help", help="pjt"), F("cust_q", "매출처"), F("base_from", "기준 기간", "date"),
            F("base_to", "기준 기간", "date"), F("due_base", "기준 납기", "select", options=[Option(value="현재", label="현재"), Option(value="최초", label="최초")]),
            F("judge_cd", "납기 판정", "code", major="5008"), F("card", "카드", hidden=True)]
    head = Head(key=[], fields=HEAD)
    tabs = [Tab(id="t1", label="호기별 출하", blocks=["units"]), Tab(id="t2", label="납품품목", blocks=["deliv"]), Tab(id="t3", label="출하 실적", blocks=["ship"])]
    jumps = [Jump(id="open_unit", label="호기 상세", target="05-02", from_="units")]
    sheets = [_sheet("units", "호기별 출하", "unit_seq", UNIT_COLS, dblclick_jump="open_unit"), _sheet("deliv", "납품품목", "deliv_seq", DELIV_COLS), _sheet("ship", "출하 실적", "ship_seq", SHIP_COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if cond.get("pjt_seq"):
            self.require_project(ctx, int(cond["pjt_seq"]), "MF_VIEW")
        b = board(s, ctx.user.user_seq, cond)
        return {"head": b["head"], "badges": b["badges"], "sheets": {"units": {"rows": b["units"]}, "deliv": {"rows": dv.deliv_rows(s, b["pids"], b["unit_seqs"])},
                                                                    "ship": {"rows": dv.ship_rows(s, b["pids"])}}}

    def jump_open_unit(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("unit_seq"):
            raise Invalid("호기 줄을 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "MF_VIEW")
        return {"program_id": "05-02", "key": {"unit_seq": rows[0]["unit_seq"]}}
