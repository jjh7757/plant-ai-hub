"""06-01 정추적 (MES 06 5.1절, 7.4·7.6절) — 조회 화면. 용해번호·자재 Lot·식별표·피스·생산 Lot·용접사·WPS·용접재료·PWHT 차지에서 시작해 **위(제품) 쪽**으로
이음·작업지시·생산 Lot·상위 품목·호기·프로젝트와 아직 쓰지 않은 잔재까지 보인다. 색인(`tr_node`·`tr_edge`)으로 만든다.

- 시트 `impacts`(영향 목록)·`units`(호기별 요약)·`remains`(남은 자재), 머리에 색인 기준 시각·시작 요약·결과 요약·경고.
  색인 기준 시각이 15분보다 오래되면 머리 `경고`에 노랑 경고 글이 들어간다(규칙 ⑤).
- 데이터 권한(8.3절): 조회조건 공장은 읽기 공장이어야 한다(403). 결과는 그 공장 마디만. 행은 등급으로 거르지 않는다(번호·상태뿐).
- 규칙 ②: 시작 구분 `계측기`는 이 화면이 계산하지 않고 05-15 [영향 조회]로 연다([계측기교정현황]).
- [원본으로 다시 보기]: 영향 목록에서 고른 마디 하나를 원본 행으로 다시 읽어 다른 칸을 알리고 `tr_diff`에 한 줄을 남긴다(규칙 ③).
- 엑셀은 메뉴의 엑셀 권한과 `tr.export_max_rows`(규칙 ④).
- Jump 인자(규칙 ⑥): 04-04 [영향 이음 보기]의 `start_kind`·`start_value`·`worker_seq`·`process`·`date_from`·`date_to`, 05-10 [정추적]의 `start_kind`·`start_value`로 열면
  바로 조회한다(조회조건 이름이 04 12절과 같다).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...sy.services import env_int
from .. import trace_services as ts
from ..services import TrReject, trace_forward
from ._common import (IMPACT_COLS, REMAIN_COLS, START_OPTIONS, UNIT_COLS, forward_args, forward_head, forward_sheets, plant_cond, read_plants, reject_to_invalid)

PID = "06-01"
ECHO = ["plant_seq", "start_kind", "start_value", "worker_seq", "wps_rev", "process", "date_from", "date_to", "pjt_no", "unit_no"]


def check_export_limit(ctx: ScreenContext, sheets: dict) -> None:
    lim = env_int("tr.export_max_rows", 20000, session=ctx.session)
    n = sum(len(b["rows"]) for b in sheets.values())
    if n > lim:
        raise Invalid(f"엑셀은 {lim}행까지입니다(지금 {n}행). 조건을 좁히십시오.")


@screen(PID)
class ForwardTraceScreen(Screen):
    module = "tr"
    name = "정추적"
    kind = "조회"
    buttons = ["query", "excel"]
    actions = [Action(id="verify", label="원본으로 다시 보기", need="read", scope="rows")]
    jumps = [
        Jump(id="to_graph", label="계보도", target="06-03", **{"from": "impacts"}),
        Jump(id="to_case", label="추적조사 만들기", target="06-04", **{"from": "head"}),
        Jump(id="to_print", label="출력", target="06-05", **{"from": "head"}),
        Jump(id="to_backward", label="역추적", target="06-02", **{"from": "impacts"}),
        Jump(id="to_joints", label="이음현황조회", target="04-11", **{"from": "impacts"}),
        Jump(id="to_tags", label="자재식별표", target="03-07", **{"from": "impacts"}),
        Jump(id="to_pieces", label="절단피스조회", target="03-08", **{"from": "impacts"}),
        Jump(id="to_gauge", label="계측기교정현황", target="05-15", **{"from": "head"}),
    ]
    cond = [
        plant_cond(),
        F("start_kind", "시작 구분", "select", required=True, options=START_OPTIONS, default="용해번호"),
        F("start_value", "시작 값", required=True),
        F("wps_rev", "WPS Rev"),
        F("process", "프로세스", "code", major="4501"),
        F("date_from", "기록 기간(부터)", "date"), F("date_to", "기록 기간(까지)", "date"),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"),
        F("include_remain", "남은 자재 포함", "check", default=True),
        F("include_void", "취소된 투입·무효 이음 포함", "check"),
        F("worker_seq", "용접사(작업자 키)", "int", hidden=True),
    ]
    head = Head(key=["head_key"], fields=[
        F("head_key", "키", hidden=True),
        F("as_of", "색인 기준 시각", "datetime", readonly=True),
        F("start_summary", "시작 요약", readonly=True),
        F("result_summary", "결과 요약", readonly=True),
        F("warning", "경고", readonly=True),
        F("plant_seq", "공장", "int", hidden=True), F("start_kind", "시작 구분", hidden=True), F("start_value", "시작 값", hidden=True),
        F("worker_seq", "용접사", "int", hidden=True), F("wps_rev", "WPS Rev", hidden=True), F("process", "프로세스", hidden=True),
        F("date_from", "기간 시작", "date", hidden=True), F("date_to", "기간 끝", "date", hidden=True),
        F("pjt_no", "프로젝트", hidden=True), F("unit_no", "호기", hidden=True),
    ])
    tabs = [Tab(id="t_impacts", label="영향 목록", blocks=["impacts"]), Tab(id="t_units", label="호기별 요약", blocks=["units"]),
            Tab(id="t_remains", label="남은 자재", blocks=["remains"])]
    sheets = [
        Sheet(id="impacts", label="영향 목록", key=["node_seq"], columns=IMPACT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="units", label="호기별 요약", key=["unit_no"], columns=UNIT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="remains", label="남은 자재", key=["key"], columns=REMAIN_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------------------------------------------------------------- 조회
    def _run(self, ctx: ScreenContext, cond: dict) -> dict:
        s = ctx.session
        start, opts = forward_args(ctx, cond)
        try:
            res = trace_forward(start, opts, session=s)
        except TrReject as e:
            raise reject_to_invalid(e) from e
        head = {"head_key": "1", **forward_head(s, start, res)}
        head.update({k: cond.get(k) for k in ECHO})
        return {"head": head, "sheets": forward_sheets(s, res)}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return self._run(ctx, cond)

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        res = self._run(ctx, cond)
        check_export_limit(ctx, res["sheets"])
        return res

    # ---------------------------------------------------------------- [원본으로 다시 보기] (규칙 ③)
    def action_verify(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows or not rows[0].get("node_seq"):
            raise Invalid("영향 목록에서 마디를 먼저 고르십시오.")
        r = ts.verify_node(int(rows[0]["node_seq"]), plants=read_plants(ctx), session=ctx.session)
        if r["note"]:
            return {"message": r["note"], "result": r}
        if r["ok"]:
            return {"message": f"{r['key']}: 원본과 같습니다.", "result": r}
        return {"message": f"{r['key']}: 원본과 다른 곳이 {len(r['diffs'])}군데 있습니다(색인 차이에 남겼습니다).", "result": r}

    # ---------------------------------------------------------------- Jump
    @staticmethod
    def _row(rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("영향 목록에서 행을 먼저 고르십시오.")
        return rows[0]

    def jump_to_graph(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        return {"cond": {"plant_seq": r.get("plant_seq"), "center_kind": _kind_name(ctx, r), "center_key": r["key"], "direction": "둘 다"}}

    def jump_to_case(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        if not h.get("start_value") and not h.get("worker_seq"):
            raise Invalid("먼저 조회하십시오.")
        return {"init": {"head": {"plant_seq": h.get("plant_seq"), "start_kind": h.get("start_kind"), "start_key": h.get("start_value"),
                                  "from_date": h.get("date_from"), "to_date": h.get("date_to")}, "sheets": {}}}

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        if not h.get("start_value") and not h.get("worker_seq"):
            raise Invalid("먼저 조회하십시오.")
        return {"cond": {"src": "정추적", **{k: h.get(k) for k in ECHO}}}

    def jump_to_backward(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        name = _kind_name(ctx, r)
        if name not in ("호기", "생산계획", "생산Lot", "이음"):
            raise Invalid("역추적은 호기·생산계획·생산 Lot·이음에서 시작합니다. 그런 행을 고르십시오.")
        return {"cond": {"plant_seq": r.get("plant_seq"), "target_kind": name, "target_key": r["key"]}}

    def jump_to_joints(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        c = {"plant_seq": r.get("plant_seq")}
        if _kind_name(ctx, r) == "이음":
            c["joint_no"] = r["key"]
        else:
            c.update(pjt_no=r.get("pjt_no"), unit_no=r.get("unit_no"))
        return {"cond": c}

    def jump_to_tags(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        name = _kind_name(ctx, r)
        if name == "식별표":
            return {"cond": {"plant_seq": r.get("plant_seq"), "tag_no": r["key"]}}
        if name == "피스":
            return {"cond": {"plant_seq": r.get("plant_seq"), "tag_no": r["key"].rsplit("-", 1)[0]}}
        if name in ("용해번호", "자재Lot"):
            return {"cond": {"plant_seq": r.get("plant_seq"), "heat_no" if name == "용해번호" else "lot_no": r["key"].split("@")[0]}}
        raise Invalid("식별표·피스·Lot·용해번호 행을 고르십시오.")

    def jump_to_pieces(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        name = _kind_name(ctx, r)
        c = {"plant_seq": r.get("plant_seq")}
        if name == "피스":
            c["piece_no"] = r["key"]
        elif name == "식별표":
            c["tag_no"] = r["key"]
        elif name == "용해번호":
            c["heat_no"] = r["key"]
        else:
            raise Invalid("피스·식별표·용해번호 행을 고르십시오.")
        return {"cond": c}

    def jump_to_gauge(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        return {"cond": {"plant_seq": h.get("plant_seq")}}


def _kind_name(ctx: ScreenContext, row: dict) -> str | None:
    from ...sy.services import code_name

    k = row.get("kind_cd") or row.get("kind")
    return code_name(k, session=ctx.session) if (k and len(str(k)) == 7 and str(k).isdigit()) else k
