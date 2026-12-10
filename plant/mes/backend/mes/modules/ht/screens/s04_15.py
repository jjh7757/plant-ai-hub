"""04-15 PWHT차지조회 (MES 04 5.23절, 7.14절, 9.3절 `weld_book_items`의 pwht). 폴더 `[MES] 용접관리`.

- 조회조건: 공장★, 장입일(기간), 상태, 프로젝트, 호기, 품목, 이음번호, 열처리로. 시트 한 줄 = 차지 한 건(`charge_services.charge_list`).
  06 데이터북이 PWHT 기록 목록을 이 조회와 같은 차지 행(`pwht_book_items`)으로 가져간다(5.23절 규칙).
- 시트의 행을 고르면(`select_query`) 그 차지로 PWHT가 반영된 이음이 아래 탭 [이음]에 온다.
- 버튼: 조회·엑셀(공용), [차트 보기](고른 차지의 차트 파일 목록과 내려받기 주소를 돌려준다. 파일은 04-14의 첨부 주소로 연다), Jump [PWHT차지](04-14).
- 읽기만 한다. 공장 데이터 권한(읽기 공장)을 건다. 등급으로 행을 거르지 않고 차트 파일은 01 첨부의 등급이 막는다(8.3절).
"""

from __future__ import annotations

from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdPlant
from ...md.screens._common import need_read_plant, plant_cond
from ...md.screens._doc_common import user_labels
from ...sy import attach_services as att
from .. import charge_services as cs
from ..models import HtCharge

PID = "04-15"

COLS = [
    F("charge_seq", "차지", "int", hidden=True),
    F("charge_no", "차지번호", readonly=True, width=120),
    F("ht_kind", "구분", "code", major="4515", readonly=True, width=80),
    F("status", "상태", "code", major="4514", readonly=True, width=80),
    F("furnace_gauge_no", "열처리로", readonly=True, width=100),
    F("load_start_at", "장입", "datetime", readonly=True, width=130),
    F("unload_end_at", "출로", "datetime", readonly=True, width=130),
    F("act_temp_min_c", "유지 최저(°C)", "int", readonly=True, width=90),
    F("act_temp_max_c", "유지 최고(°C)", "int", readonly=True, width=90),
    F("act_hold_min", "유지 시간(분)", "int", readonly=True, width=90),
    F("act_heat_rate_max", "최대 승온(°C/h)", "int", readonly=True, width=100),
    F("act_cool_rate_max", "최대 냉각(°C/h)", "int", readonly=True, width=100),
    F("item_count", "장입 품목 수", "int", readonly=True, width=90),
    F("wo_nos", "작업지시번호", readonly=True, width=200),
    F("judge", "판정", "code", major="6034", readonly=True, width=70),
    F("judged_by_nm", "검토한 사람", readonly=True, width=90),
    F("judged_at", "판정일", "datetime", readonly=True, width=130),
]
JOINT_COLS = [
    F("joint_seq", "이음", "int", hidden=True),
    F("joint_no", "이음번호", readonly=True, width=130),
    F("status", "이음 상태", "code", major="4504", readonly=True, width=80),
    F("repair_rev", "차수", "int", readonly=True, width=50),
    F("location", "위치", readonly=True, width=100),
    F("pwht_done_at", "PWHT 반영일시", "datetime", readonly=True, width=140),
    F("last_insp_no", "최근 검사번호", readonly=True, width=120),
]


@screen(PID)
class ChargeListScreen(Screen):
    module = "ht"
    name = "PWHT차지조회"
    kind = "조회"
    actions = [Action(id="chart", label="차트 보기", need="read", scope="rows")]
    jumps = [Jump(id="to_charge", label="PWHT차지", target="04-14", **{"from": "charges"})]
    cond = [
        plant_cond(),
        F("load_date_from", "장입일(부터)", "date"),
        F("load_date_to", "장입일(까지)", "date"),
        F("status", "상태", "code", major="4514"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("item_seq", "품목", "help", help="item"),
        F("joint_no", "이음번호"),
        F("furnace_gauge_no", "열처리로"),
    ]
    sheets = [
        Sheet(id="charges", label="PWHT 차지", key=["charge_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
              select_query=True, dblclick_jump="to_charge"),
        Sheet(id="joints", label="이음", key=["joint_seq"], columns=JOINT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [Tab(id="joints", label="이음", blocks=["joints"])]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond["plant_seq"])
        if key and key.get("charge_seq"):  # 시트 행을 고름: 아래 탭 [이음]만 바꾼다
            ch = s.get(HtCharge, int(key["charge_seq"]))
            if ch is None:
                raise NotFound("차지가 없습니다. 다시 조회하십시오.")
            need_read_plant(ctx, ch.plant_seq)
            return {"sheets": {"joints": {"rows": cs.pwht_joints(ch.charge_seq, session=s)}}}
        rows = cs.charge_list(cond["plant_seq"], load_from=cond.get("load_date_from"), load_to=cond.get("load_date_to"), status=cond.get("status"),
                              pjt_no=cond.get("pjt_no"), unit_no=cond.get("unit_no"), item_seq=cond.get("item_seq"),
                              joint_no=cond.get("joint_no"), furnace_gauge_no=cond.get("furnace_gauge_no"), session=s)
        who = user_labels(s, {r.get("judged_by") for r in rows})
        for r in rows:
            r["judged_by_nm"] = who.get(r.get("judged_by"))
        return {"head": None, "sheets": {"charges": {"rows": rows}, "joints": {"rows": []}}}

    # ---------------------------------------------------------------- 처리 버튼
    def action_chart(self, ctx: ScreenContext, key, rows, params) -> dict:
        """고른 차지의 차트 파일 목록. 파일은 04-14의 첨부 주소(`/api/v1/mes/sy/attach/{묶음}/{순번}?program_id=04-14`)로 연다."""
        s = ctx.session
        seq = (rows[0].get("charge_seq") if rows else None) or (key or {}).get("charge_seq")
        if not seq:
            raise Invalid("차지를 먼저 고르십시오.")
        ch = s.get(HtCharge, int(seq))
        if ch is None:
            raise NotFound("차지가 없습니다. 다시 조회하십시오.")
        need_read_plant(ctx, ch.plant_seq)
        if not ch.chart_attach_group_seq:
            raise Conflict(f"차지 {ch.charge_no}에는 차트 파일이 없습니다.", code="no_chart")
        files = att.attach_list(ch.chart_attach_group_seq, session=s)
        if not files:
            raise Conflict(f"차지 {ch.charge_no}에는 차트 파일이 없습니다.", code="no_chart")
        return {"message": f"차지 {ch.charge_no} 차트 파일 {len(files)}개",
                "result": {"attach_group_seq": ch.chart_attach_group_seq,
                           "files": [{"serl": f["serl"], "file_name": f["file_name"], "file_size": f["file_size"],
                                      "url": f"/api/v1/mes/sy/attach/{ch.chart_attach_group_seq}/{f['serl']}?program_id=04-14"} for f in files]}}

    # ---------------------------------------------------------------- Jump
    def jump_to_charge(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("charge_seq"):
            raise Invalid("차지를 먼저 고르십시오.")
        ch = ctx.session.get(HtCharge, int(rows[0]["charge_seq"]))
        if ch is None:
            raise NotFound("차지가 없습니다. 다시 조회하십시오.")
        need_read_plant(ctx, ch.plant_seq)
        p = ctx.session.get(MdPlant, ch.plant_seq)
        return {"program_id": "04-14", "cond": {"plant_seq": p.plant_seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name,
                                                  "charge_no": ch.charge_no}}
