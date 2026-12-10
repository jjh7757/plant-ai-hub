"""04-11 이음현황조회 (MES 04 5.19절).

작업지시별 이음 상태 요약(위 시트)과 이음 행(아래 시트). 무효 이음은 수에서 뺀다. 06 계보 화면이 이음을 열 때 이 화면의 이음 행 보기를 쓴다
(`wd/weldmap_services.py` `joint_display_rows`).

- 데이터 권한(8.3절): 공장으로만 거른다(조회조건 `공장`★은 읽기 공장이어야 한다, 403). 등급으로 거르지 않는다(이음 행에는 도면 내용이 없다).
- 위 시트의 행을 고르면(`select_query`) 그 작업지시의 이음만 아래 시트에 다시 그린다. 조회조건은 그대로 적용된다.
- 조회조건 `용접일(기간)`은 그 기간에 시작한(취소 아닌) 패스가 있는 이음이다. `보수 있는 이음만`은 보수 차수가 1 이상인 이음, `PWHT 요구 미완료만`은
  PWHT 요구가 있고 아직 반영되지 않은 이음이다.
"""

from __future__ import annotations

from datetime import date

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from .. import weldmap_services as wm
from ._common import need_read_plant, plant_cond, truth
from ._map_common import DISPLAY_COLS, WO_SUM_COLS, wo_cond

PID = "04-11"


def _day(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("날짜 형식이 맞지 않습니다.") from None


@screen(PID)
class JointStatusScreen(Screen):
    module = "wd"
    name = "이음현황조회"
    kind = "조회"
    jumps = [
        Jump(id="to_print", label="일람표 출력", target="04-18", **{"from": "wos"}),
        Jump(id="to_weldmap", label="이음일람표", target="04-10", **{"from": "wos"}),
        Jump(id="to_welds", label="용접기록조회", target="04-12", **{"from": "joints"}),
        Jump(id="to_repairs", label="보수현황", target="04-13", **{"from": "joints"}),
    ]
    cond = [
        plant_cond(),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("item_seq", "품목", "help", help="item"),
        F("erp_wo_no", "작업지시번호"),
        F("joint_no", "이음번호"),
        F("statuses", "이음 상태", "multi", major="4504"),
        F("welder_seq", "용접사", "help", help="welder"),
        F("wps_no", "WPS"),
        F("weld_from", "용접일(부터)", "date"),
        F("weld_to", "용접일(까지)", "date"),
        F("has_repair", "보수 있는 이음만", "check"),
        F("pwht_pending", "PWHT 요구 미완료만", "check"),
    ]
    sheets = [
        Sheet(id="wos", label="작업지시별 요약", key=["wo_seq"], columns=WO_SUM_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="joints", label="이음", key=["joint_seq"], columns=DISPLAY_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------------------------------------------------------------- 조회
    @staticmethod
    def _filters(cond: dict) -> dict:
        st = cond.get("statuses")
        return {"pjt_no": cond.get("pjt_no"), "unit_no": cond.get("unit_no"), "item_seq": cond.get("item_seq"), "erp_wo_no": cond.get("erp_wo_no"),
                "joint_no": cond.get("joint_no"), "statuses": [x for x in str(st).split(",") if x.strip()] if st else None,
                "welder_seq": cond.get("welder_seq"), "wps_no": cond.get("wps_no"), "weld_from": _day(cond.get("weld_from")),
                "weld_to": _day(cond.get("weld_to")), "has_repair": truth(cond.get("has_repair")), "pwht_pending": truth(cond.get("pwht_pending"))}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond["plant_seq"])
        f = self._filters(cond)
        if key and key.get("wo_seq") and ctx.query_from == "wos":  # 위 시트의 행을 고름: 아래 시트만
            return {"sheets": {"joints": {"rows": wm.status_joint_rows(cond["plant_seq"], session=s, wo_seq=int(key["wo_seq"]), **f)}}}
        return {"sheets": {"wos": {"rows": wm.status_wo_rows(cond["plant_seq"], session=s, **f)},
                           "joints": {"rows": wm.status_joint_rows(cond["plant_seq"], session=s, **f)}}}

    # ---------------------------------------------------------------- Jump
    def _wo_row(self, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("행을 먼저 고르십시오.")
        return rows[0]

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"cond": wo_cond(ctx, self._wo_row(rows), print_kind="일람표")}

    def jump_to_weldmap(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"cond": wo_cond(ctx, self._wo_row(rows))}

    def jump_to_welds(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._wo_row(rows)
        return {"cond": wo_cond(ctx, r, joint_no=r.get("joint_no"))}

    def jump_to_repairs(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._wo_row(rows)
        return {"cond": wo_cond(ctx, r, joint_no=r.get("joint_no"))}
