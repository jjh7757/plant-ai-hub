"""04-18 이음일람표출력 (출력, MES 04 5.26절, 8.1·8.3절).

- 04-10 [출력]·[꼬리표 출력], 04-11 [일람표 출력]이 여는 출력 화면이다. 메뉴에는 없다(2절). 06 데이터북의 파일 만들기도 같은 출력을 쓴다
  (`wd/print_api.py` `weldmap_pdf`).
- 화면은 **조회조건 + 미리 보기 시트 + 머리(출력물의 머리 미리 보기) + [출력] 버튼**이다(02-08과 같은 모양). [출력]은 `open_url`로 PDF 주소를 돌려준다.
  `출력 종류`가 `일람표`면 일람표 PDF, `꼬리표`면 이음 꼬리표 PDF(이음번호를 쉼표로 주면 그 이음만).
- 공용 화면 틀은 액션에 조회조건을 싣지 않는다(키와 고른 행만). 그래서 머리를 숨은 칸(조회조건의 되울림)으로 두고 [출력]이 마지막으로 조회한 조건을 `key`로 받는다.
- 출력 권한(01 7.1절 `출력`)이 없으면 [출력]은 403이다(주소도 같은 판정). 조회·미리 보기는 읽기 권한이면 된다.
- 데이터 권한(8.3절): 공장은 읽기 공장(403). 이음 행은 등급으로 거르지 않는다.
"""

from __future__ import annotations

from urllib.parse import urlencode

from plant_common import clock
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen

from ...md.models import MdWorker
from ...wo.models import WoWorkorder
from sqlalchemy import select

from .. import print_api as pa
from .. import weldmap_services as wm
from ._common import need_read_plant, plant_cond
from ._map_common import DISPLAY_COLS

PID = "04-18"
ECHO = ["plant_seq", "erp_wo_no", "print_kind", "joint_nos"]
KINDS = [{"value": "일람표", "label": "일람표"}, {"value": "꼬리표", "label": "꼬리표"}]


@screen(PID)
class WeldmapPrintScreen(Screen):
    module = "wd"
    name = "이음일람표출력"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("erp_wo_no", "작업지시번호", required=True),
        F("print_kind", "출력 종류", "select", options=KINDS, default="일람표"),
        F("joint_nos", "이음번호(꼬리표, 쉼표)"),
    ]
    head = Head(key=ECHO, fields=[
        F("title", "제목", readonly=True, width=3),
        F("pjt_no", "프로젝트", readonly=True, width=2),
        F("unit_no", "호기", readonly=True, width=2),
        F("item_name", "품명", readonly=True, width=3),
        F("item_no", "품번", readonly=True, width=3),
        F("drawing_text", "도면번호·Rev", readonly=True, width=3),
        F("confirmed_text", "일람표 확정", readonly=True, width=3),
        F("printer", "출력자", readonly=True, width=3),
        F("printed_at", "출력일시", "datetime", readonly=True, width=3),
        F("grade", "등급", readonly=True, width=2),
        F("plant_seq", "공장", "int", hidden=True),
        F("erp_wo_no", "작업지시번호", hidden=True),
        F("print_kind", "출력 종류", hidden=True),
        F("joint_nos", "이음번호", hidden=True),
    ])
    sheets = [Sheet(id="rows", label="미리 보기", key=["joint_seq"], columns=DISPLAY_COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="print", label="출력", need="read", scope="doc")]

    def _raw(self, cond: dict, key: dict | None) -> dict:
        if key and key.get("plant_seq"):
            return {**cond, **{k: v for k, v in key.items() if v not in (None, "")}}
        return cond

    def _map(self, ctx: ScreenContext, raw: dict):
        s = ctx.session
        need_read_plant(ctx, raw.get("plant_seq"))
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(raw.get("erp_wo_no") or "").strip())).first()
        mp = wm.weldmap_get(wo_seq=w.wo_seq, session=s) if w is not None else None
        if mp is not None and mp.plant_seq != raw.get("plant_seq"):
            mp = None
        return mp

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        raw = self._raw(cond, key)
        mp = self._map(ctx, raw)
        if mp is None:
            return {"head": None, "sheets": {"rows": {"rows": []}}}
        data = pa.print_data(s, mp)
        h = data["head"]
        w = s.get(MdWorker, ctx.user.emp_seq) if ctx.user.emp_seq else None
        printer = f"{w.worker_name} ({w.emp_no})" if w else (ctx.user.user_name or ctx.user.user_id)
        kind = raw.get("print_kind") or "일람표"
        rows = [{k: v for k, v in r.items()} for r in data["rows"]]
        nos = [x.strip() for x in str(raw.get("joint_nos") or "").split(",") if x.strip()]
        if kind == "꼬리표" and nos:
            rows = [r for r in rows if r["joint_no"] in nos]
        head = {"title": "이음 꼬리표" if kind == "꼬리표" else "용접 이음 일람표(Weld Map)", "pjt_no": h["pjt_no"], "unit_no": h["unit_no"],
                "item_name": h["item_name"], "item_no": h["item_no"], "drawing_text": f"{h['drawing_no']} Rev.{h['dwg_rev_no']}",
                "confirmed_text": h["confirmed_text"], "printer": printer, "printed_at": clock.now(), "grade": h["grade"],
                "plant_seq": mp.plant_seq, "erp_wo_no": h["erp_wo_no"], "print_kind": kind, "joint_nos": ",".join(nos) or None}
        return {"head": head, "sheets": {"rows": {"rows": rows}}}

    def action_print(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """PDF 주소를 `open_url`로 돌려준다. 출력 권한(01 7.1절)이 없으면 403 — 주소도 같은 판정을 다시 한다."""
        if not ctx.auth.can_print:
            raise Forbidden("'이음일람표출력'을 출력할 권한이 없습니다.")
        if not key or not key.get("erp_wo_no"):
            raise Invalid("먼저 조회하십시오.")
        mp = self._map(ctx, key)
        if mp is None:
            raise Invalid("이 작업지시에는 이음 일람표가 없습니다.")
        q = {"erp_wo_no": key["erp_wo_no"]}
        if (key.get("print_kind") or "일람표") == "꼬리표":
            if key.get("joint_nos"):
                q["joint_nos"] = key["joint_nos"]
            return {"message": "이음 꼬리표를 엽니다.", "open_url": "/api/v1/mes/wd/print/joint-tags?" + urlencode(q)}
        return {"message": "이음 일람표를 엽니다.", "open_url": "/api/v1/mes/wd/print/weldmap?" + urlencode(q)}
