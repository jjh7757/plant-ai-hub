"""05-02 호기 상세 (설계서 05 5.2절) — 05-01·05-10에서 여는 창. 머리(호기품명·호기번호·프로젝트·출하 상태·납기 판정)와 탭 `기본정보`·`납품품목`·`모듈`·`출하 실적`·`변경 이력`.

고칠 수 있는 칸이 없다(원천 ERP). 프로젝트의 `MF_VIEW`를 판정한다. 납기 판정·출하 실적은 다음 묶음(납기)이 채우기 전에는 비어 있다.
출하 마일스톤·예상 출하일·출하 여유는 02 `unit_forecast`의 저장된 값이다.
"""

from __future__ import annotations

from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from .. import detail_view as dv
from ..models import MfUnit

HEAD = [
    F("unit_seq", "호기", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("erp_unit_no", "호기번호", readonly=True),
    F("unit_name", "호기품명", readonly=True), F("pjt_no", "프로젝트번호", readonly=True), F("ship_status", "출하 상태", readonly=True),
    F("due_judge", "납기 판정", readonly=True), F("unit_order", "순번", "int", readonly=True), F("spec", "규격", readonly=True),
    F("orig_deliv_date", "최초 납품예정일", "date", readonly=True), F("deliv_plan_date", "현재 납품예정일", "date", readonly=True),
    F("shift_days", "납기 변경일수", "int", readonly=True), F("ship_ms_label", "출하 마일스톤", readonly=True),
    F("ship_ms_plan_to", "출하 마일스톤 계획완료", "date", readonly=True), F("fc_ship_date", "예상 출하일", "date", readonly=True),
    F("float_days", "출하 여유", "int", readonly=True), F("forecast_at", "예상 일정 계산 시각", "datetime", readonly=True),
    F("judged_at", "판정 시각", "datetime", readonly=True), F("deliv_date", "납품일", "date", readonly=True),
    F("deliv_inv_no", "납품 거래명세서번호", readonly=True), F("last_rev", "마지막 반영 차수", readonly=True), F("sec_grade", "등급", "code", major="1008", readonly=True),
]
INFO = [f.name for f in HEAD if not f.hidden][5:]


def _sheet(sid, label, key, cols, **kw):
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False, **kw)


DELIV = [F("deliv_seq", "품목", "int", hidden=True), F("deliv_kind_name", "납품구분", readonly=True, width=80), F("item_no", "품번", readonly=True, width=110),
         F("item_name", "품명", readonly=True, width=160), F("spec", "규격", readonly=True, width=100), F("qty_unit", "단위", readonly=True, width=50),
         F("qty", "납품수량", "qty", readonly=True, width=80), F("delivered_qty", "기납품수량", "qty", readonly=True, width=80), F("remain_qty", "잔량", "qty", readonly=True, width=80),
         F("deliv_plan_date", "납품예정일", "date", readonly=True, width=90), F("last_deliv_date", "마지막 납품일", "date", readonly=True, width=90),
         F("non_sales_yn", "매출대상외", "check", readonly=True, width=70)]
MODS = [F("module_seq", "모듈", "int", hidden=True), F("module_no", "모듈 번호", readonly=True, width=80), F("module_name", "모듈명", readonly=True, width=140),
        F("module_kind_cd", "모듈 구분", "code", major="5001", readonly=True, width=100), F("status", "작업 상태", readonly=True, width=70),
        F("module_text", "하위 작업", readonly=True, width=70), F("done_rate", "완료율", "rate", readonly=True, width=60),
        F("plan_from", "계획시작", "date", readonly=True, width=90), F("plan_to", "계획완료", "date", readonly=True, width=90),
        F("act_to", "실적완료", "date", readonly=True, width=90), F("ncr_cnt", "미결 NCR", "int", readonly=True, width=70)]
SHIP = [F("ship_seq", "출하", "int", hidden=True), F("inv_no", "거래명세서번호", readonly=True, width=120), F("inv_serl", "행", "int", readonly=True, width=40),
        F("ship_kind", "구분", readonly=True, width=70), F("deliv_date", "납품일", "date", readonly=True, width=90), F("item_name", "납품품목", readonly=True, width=160),
        F("qty", "수량", "qty", readonly=True, width=80), F("recv_at", "수신일시", "datetime", readonly=True, width=140)]
HIST = [F("unit_hist_seq", "이력", "int", hidden=True), F("pjt_rev", "차수", readonly=True, width=50), F("change_name", "바뀐 항목", readonly=True, width=90),
        F("before_val", "바꾸기 전", readonly=True, width=140), F("after_val", "바꾼 뒤", readonly=True, width=140), F("if_no", "인터페이스", readonly=True, width=90),
        F("recv_at", "수신일시", "datetime", readonly=True, width=140)]


@screen("05-02")
class UnitDetailScreen(PmsScreen):
    module = "mf"
    menu_cd = ("MFG02", "PIN12", "MFG06", "PIN13", "MFG05")  # 05-01·05-10·05-11·05-09에서 열린다
    in_menu = False
    name = "호기 상세"
    kind = "입력"
    buttons = ["query"]
    cond = [F("unit_seq", "호기", "int")]
    head = Head(key=["unit_seq"], fields=HEAD)
    tabs = [Tab(id="info", label="기본정보", blocks=[], head_fields=INFO), Tab(id="deliv", label="납품품목", blocks=["deliv"]),
            Tab(id="modules", label="모듈", blocks=["modules"]), Tab(id="ship", label="출하 실적", blocks=["ship"]), Tab(id="hist", label="변경 이력", blocks=["hist"])]
    sheets = [_sheet("deliv", "납품품목", "deliv_seq", DELIV), _sheet("modules", "모듈", "module_seq", MODS, dblclick_jump="open_module"),
              _sheet("ship", "출하 실적", "ship_seq", SHIP), _sheet("hist", "변경 이력", "unit_hist_seq", HIST)]
    jumps = [Jump(id="open_module", label="모듈 상세", target="05-03", from_="modules")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("unit_seq") or cond.get("unit_seq")
        if not seq:
            raise Invalid("호기를 정해야 합니다.")
        u = s.get(MfUnit, int(seq))
        if u is None:
            raise NotFound("호기를 찾을 수 없습니다.")
        self.require_project(ctx, u.pjt_seq, "MF_VIEW")
        return {"head": dv.unit_head(s, u), "sheets": {"deliv": {"rows": dv.unit_deliv_rows(s, u.unit_seq)}, "modules": {"rows": dv.module_rows_of_unit(s, u)},
                                                       "ship": {"rows": dv.unit_ship_rows(s, u.unit_seq)}, "hist": {"rows": dv.unit_hist_rows(s, u.unit_seq)}}}

    def jump_open_module(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("module_seq"):
            raise Invalid("모듈을 고르십시오.")
        return {"program_id": "05-03", "key": {"module_seq": rows[0]["module_seq"]}}
