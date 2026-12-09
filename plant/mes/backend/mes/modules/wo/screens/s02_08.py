"""02-08 작업지시목록 (출력, MES 02 5.8절, 9.4절 `GET /api/v1/mes/wo/print/list`, 8.1·8.3절).

- 02-03 [출력](지금 조회조건)과 02-04 [작업지시목록](고른 행)이 여는 출력 화면이다. 메뉴에는 없다(2절).
- 화면은 **조회조건 + 미리 보기 시트 + 머리(출력물의 머리 미리 보기) + [출력] 버튼**이다. [출력]은 `open_url`로 PDF 주소를 돌려준다
  (`print_api.py`, 인쇄는 브라우저가 한다. 규칙 ④).
- 조회조건(= 5.8절 "출력 조건 창"): 공장★, 작업반(여럿, 작업반코드를 쉼표로), 기간(예정 기간이 겹치는 것), 상태(기본 배분·진행), ☐배정 인원 넣기,
  ☐공정완료 넣기, 용지(A4 가로). 02-04가 고른 행을 넘길 때를 위해 `작업지시번호`(`wo_nos`, 쉼표)를 더 둔다 — 있으면 상태·기간으로 거르지 않는다.
- 공용 화면 틀은 액션에 조회조건을 싣지 않는다(키와 고른 행만). 그래서 머리를 숨은 칸 9개(조회조건의 되울림)로 두고 그 칸들을 머리 키로 삼아
  [출력]이 마지막으로 조회한 조건을 `key`로 받는다. 보이는 머리 칸은 출력물 머리의 미리 보기다: 제목, 공장, 작업반(반장), 기간, 출력자, 출력일시, 등급.
- 출력 권한(01 7.1절 `출력`)이 없으면 [출력]은 403이다(주소도 같은 판정). 조회·미리 보기는 읽기 권한이면 된다.
- 데이터 권한(8.3절, 규칙 ③): 공장은 읽기 공장(403), 등급이 열람 상한을 넘는 작업지시는 미리 보기와 PDF 모두에 넣지 않는다.
"""

from __future__ import annotations

from urllib.parse import urlencode

from plant_common import clock
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen

from ...md.models import MdWorker
from ..query_services import PrintCond, parse_print_cond, print_data
from ._common import need_read_plant, plant_cond, scope

PID = "02-08"

ECHO = ["plant_seq", "crew_cds", "plan_from", "plan_to", "statuses", "with_assign", "with_done", "wo_nos", "paper"]

COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("crew_label", "작업반", readonly=True, width=190),
    F("sort_no", "작업 순서", "int", readonly=True, width=70),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("status", "상태", "code", major="2501", readonly=True, width=70),
    F("marks", "표시", readonly=True, width=100),
    F("proc_text", "공정·순서", readonly=True, width=90),
    F("item_no", "품번", readonly=True, width=110),
    F("item_name", "품명", readonly=True, width=160),
    F("unit_name", "호기품명", readonly=True, width=140),
    F("drawing_no", "도면번호", readonly=True, width=100),
    F("plan_text", "예정 시작 ~ 예정 종료", readonly=True, width=170),
    F("plan_shift", "조업", "code", major="2505", readonly=True, width=60),
    F("assign_text", "배정 인원", readonly=True, width=200),
    F("ncr_no", "원부적합번호", readonly=True, width=110),
    F("check", "확인", readonly=True, width=50),  # 5.8절 본문의 확인 칸(빈 칸). PDF에도 같은 빈 칸이 있다
]


@screen(PID)
class WoPrintScreen(Screen):
    module = "wo"
    name = "작업지시목록"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("crew_cds", "작업반(코드, 여럿은 쉼표)"),
        F("plan_from", "기간(부터)", "date"),
        F("plan_to", "기간(까지)", "date"),
        F("statuses", "상태(기본 배분·진행)", "multi", major="2501"),
        F("with_assign", "배정 인원 넣기", "check"),
        F("with_done", "공정완료 넣기", "check"),
        F("paper", "용지", "select", options=[{"value": "A4 가로", "label": "A4 가로"}], default="A4 가로"),
        F("wo_nos", "작업지시번호(쉼표)"),
    ]
    head = Head(key=ECHO, fields=[
        F("title", "제목", readonly=True, width=3),
        F("plant_nm", "공장", readonly=True, width=3),
        F("crew_text", "작업반(반장)", readonly=True, width=6),
        F("period_text", "기간", readonly=True, width=3),
        F("printer", "출력자", readonly=True, width=3),
        F("printed_at", "출력일시", "datetime", readonly=True, width=3),
        F("sec_grade", "등급", "code", major="1511", readonly=True, width=2),
        F("plant_seq", "공장", "int", hidden=True),
        F("crew_cds", "작업반", hidden=True),
        F("plan_from", "기간(부터)", "date", hidden=True),
        F("plan_to", "기간(까지)", "date", hidden=True),
        F("statuses", "상태", hidden=True),
        F("with_assign", "배정 인원 넣기", "check", hidden=True),
        F("with_done", "공정완료 넣기", "check", hidden=True),
        F("wo_nos", "작업지시번호", hidden=True),
        F("paper", "용지", hidden=True),
    ])
    sheets = [Sheet(id="rows", label="미리 보기", key=["wo_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="print", label="출력", need="read", scope="doc")]

    # ---------- 조회(미리 보기) ----------
    def _cond_from(self, cond: dict, key: dict | None) -> dict:
        """[출력] 뒤의 다시 조회는 머리 키(마지막 조회 조건)로 온다."""
        if key and key.get("plant_seq"):
            return {**cond, **{k: v for k, v in key.items() if v not in (None, "")}}
        return cond

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        raw = self._cond_from(cond, key)
        need_read_plant(ctx, raw.get("plant_seq"))
        pc = parse_print_cond(s, {k: _str(v) for k, v in raw.items()})
        data = print_data(s, scope(ctx), pc)
        rows = []
        for g in data["groups"]:
            for r in g["rows"]:
                rows.append({**{k: v for k, v in r.items() if k != "plan_shift_name"}, "crew_label": g["label"]})
        w = s.get(MdWorker, ctx.user.emp_seq) if ctx.user.emp_seq else None
        printer = f"{w.worker_name} ({w.emp_no})" if w else (ctx.user.user_name or ctx.user.user_id)
        if pc.wo_nos:
            period = f"선택한 작업지시 {len(pc.wo_nos)}건"
        elif pc.plan_from or pc.plan_to:
            period = f"{pc.plan_from.isoformat() if pc.plan_from else ''} ~ {pc.plan_to.isoformat() if pc.plan_to else ''}"
        else:
            period = "전체"
        head = {
            "title": "작업지시 목록", "plant_nm": data["plant"].plant_name if data["plant"] else None,
            "crew_text": ", ".join(g["label"] for g in data["groups"]), "period_text": period, "printer": printer,
            "printed_at": clock.now(), "sec_grade": data["grade"],
            **{k: v for k, v in pc.as_query().items() if k in ("crew_cds", "plan_from", "plan_to", "statuses", "wo_nos", "paper")},
            "plant_seq": pc.plant_seq, "with_assign": pc.with_assign, "with_done": pc.with_done,
        }
        for k in ("crew_cds", "plan_from", "plan_to", "statuses", "wo_nos"):
            head.setdefault(k, None)
        return {"head": head, "sheets": {"rows": {"rows": rows}}}

    # ---------- [출력] ----------
    def action_print(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """PDF 주소를 `open_url`로 돌려준다. 출력 권한(01 7.1절)이 없으면 403 — 주소도 같은 판정을 다시 한다."""
        if not ctx.auth.can_print:
            raise Forbidden("'작업지시목록'을 출력할 권한이 없습니다.")
        if not key or not key.get("plant_seq"):
            raise Invalid("먼저 조회하십시오.")
        need_read_plant(ctx, key.get("plant_seq"))
        pc: PrintCond = parse_print_cond(ctx.session, {k: _str(v) for k, v in key.items()})
        return {"message": "작업지시목록을 엽니다.", "open_url": "/api/v1/mes/wo/print/list?" + urlencode(pc.as_query())}


def _str(v):
    """머리 키·조회조건의 값(날짜·불린 등)을 `parse_print_cond`가 받는 글로."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "1" if v else "0"
    return str(v) if not isinstance(v, (str, int)) else v

