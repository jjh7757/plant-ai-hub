"""06-03 계보도 (MES 06 5.3절, 7.4·7.5절, 9.2절 `GET /api/v1/mes/tr/graph`) — 나무 그림. 중심 마디에서 위(제품 쪽)·아래(재료 쪽)로 `깊이`만큼의 마디·간선.

그림은 시트로 그릴 수 없어 `kind = custom` + `component = TrGraph`이고, 설계서 9.2절의 주소 `GET /api/v1/mes/tr/graph?kind=&key=&dir=&depth=`를 `graph_api.py`가 글자 그대로 만든다
(그 주소도 이 화면의 읽기 권한과 공장 데이터 권한을 거친다). 같은 값을 화면 틀의 `query`(시트 `nodes`·`edges`)로도 준다 — 그림이 없는 환경과 엑셀이 쓴다.

- 마디의 `depth`는 중심 0, 위(제품 쪽)는 양수, 아래(재료 쪽)는 음수다. `side`는 중심·위·아래·기록. 간선의 `class`가 계보면 실선, 기록이면 점선, `is_void`면 회색이다(5.3절 그림).
- 한 번에 500개까지(규칙 ①). 넘으면 깊이순으로 자르고 `truncated`와 안내 글을 준다. 머리에 색인 기준 시각(규칙 ②).
- 마디를 고르면 오른쪽에 그 마디의 원본 요약과 Jump(피스·식별표 → 03-08·03-07, 이음 → 04-11, 검사 → 05-09, 부적합 → 05-10, 생산 Lot → 03-10, 차지 → 04-15, 작업지시 → 02-03).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, Screen, ScreenContext, Sheet, screen

from ...sy.services import code_name
from .. import trace_services as ts
from ..services import TrReject
from ._common import flag_default, need_read_plant, plant_cond, reject_to_invalid

PID = "06-03"
CENTER_KINDS = ("프로젝트", "호기", "생산계획", "생산Lot", "작업지시", "이음", "피스", "식별표", "자재Lot", "용해번호", "용접사", "WPS", "PWHT차지", "검사", "부적합")
DIR_OPTIONS = [{"value": v, "label": v} for v in ("둘 다", "위로", "아래로")]
NODE_COLS = [
    F("node_seq", "마디", "int", hidden=True), F("plant_seq", "공장", "int", hidden=True), F("side", "구분", readonly=True, width=55),
    F("depth", "깊이", "int", readonly=True, width=45), F("kind_cd", "마디종류", "code", major="6501", readonly=True, width=75),
    F("key", "번호", readonly=True, width=180), F("label", "표시", readonly=True, width=230), F("state", "상태", readonly=True, width=80),
    F("unit_no", "호기번호", readonly=True, width=130), F("is_void", "무효", "check", readonly=True, width=50),
]
EDGE_COLS = [
    F("edge_seq", "간선", "int", hidden=True), F("kind_cd", "간선종류", "code", major="6502", readonly=True, width=75),
    F("class_cd", "분류", "code", major="6503", readonly=True, width=55), F("from_key", "아래 마디", readonly=True, width=170),
    F("to_key", "위 마디", readonly=True, width=170), F("repair_rev", "차수", "int", readonly=True, width=45), F("attr", "속성", readonly=True, width=70),
    F("at", "일시", "datetime", readonly=True, width=130), F("is_void", "무효", "check", readonly=True, width=50),
]


def graph_rows(res: dict) -> dict:
    nodes = res["nodes"]
    key_of = {n["node_seq"]: n["key"] for n in nodes}
    return {"nodes": {"rows": nodes}, "edges": {"rows": [{**e, "from_key": key_of.get(e["from"]), "to_key": key_of.get(e["to"])} for e in res["edges"]]}}


@screen(PID)
class GraphScreen(Screen):
    module = "tr"
    name = "계보도"
    kind = "custom"
    component = "TrGraph"
    buttons = ["query", "excel"]
    jumps = [
        Jump(id="to_forward", label="이 마디에서 정추적", target="06-01", **{"from": "nodes"}),
        Jump(id="to_backward", label="이 마디에서 역추적", target="06-02", **{"from": "nodes"}),
        Jump(id="to_print", label="출력", target="06-05", **{"from": "head"}),
        Jump(id="to_source", label="원본 화면", target="04-11", **{"from": "nodes"}),
    ]
    cond = [
        plant_cond(),
        F("center_kind", "중심 마디 구분", "select", required=True, options=[{"value": k, "label": k} for k in CENTER_KINDS], default="식별표"),
        F("center_key", "중심 마디 값", required=True),
        F("direction", "방향", "select", options=DIR_OPTIONS, default="둘 다"),
        F("depth", "깊이", "int", default=3),
        F("show_records", "기록 간선 보이기", "check", default=True),
    ]
    head = Head(key=["head_key"], fields=[
        F("head_key", "키", hidden=True), F("as_of", "색인 기준 시각", "datetime", readonly=True), F("summary", "요약", readonly=True),
        F("warning", "경고", readonly=True), F("plant_seq", "공장", "int", hidden=True), F("center_kind", "중심 구분", hidden=True),
        F("center_key", "중심 값", hidden=True), F("direction", "방향", hidden=True), F("depth", "깊이", "int", hidden=True),
        F("show_records", "기록 간선", "check", hidden=True),
    ])
    sheets = [
        Sheet(id="nodes", label="마디", key=["node_seq"], columns=NODE_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="edges", label="간선", key=["edge_seq"], columns=EDGE_COLS, editable=False, row_add=False, row_delete=False),
    ]

    def _run(self, ctx: ScreenContext, cond: dict) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        if not cond.get("center_key"):
            raise Invalid("중심 마디 값을 넣으십시오.")
        try:
            res = ts.graph(cond.get("center_kind") or "식별표", str(cond["center_key"]).strip(), direction=cond.get("direction") or "둘 다",
                           depth=int(cond.get("depth") or 3), show_records=flag_default(cond, "show_records", True), plants=[plant], session=s)
        except TrReject as e:
            raise reject_to_invalid(e) from e
        n = len(res["nodes"])
        summary = ("색인에서 찾지 못했습니다." if res["center"] is None else f"마디 {n}개 · 간선 {len(res['edges'])}개" + (" · 줄였습니다" if res["truncated"] else ""))
        warn = " / ".join(([res["message"]] if res.get("message") else []) + res["warnings"]) or None
        head = {"head_key": "1", "as_of": res["as_of"], "summary": summary, "warning": warn, "plant_seq": plant, "center_kind": cond.get("center_kind"),
                "center_key": cond.get("center_key"), "direction": cond.get("direction") or "둘 다", "depth": cond.get("depth") or 3,
                "show_records": flag_default(cond, "show_records", True)}
        return {"head": head, "sheets": graph_rows(res)}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return self._run(ctx, cond)

    # ---------------------------------------------------------------- Jump
    @staticmethod
    def _node(ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("그림의 마디를 먼저 고르십시오.")
        r = dict(rows[0])
        k = r.get("kind_cd") or r.get("kind")
        r["kind_name"] = code_name(k, session=ctx.session) if (k and len(str(k)) == 7 and str(k).isdigit()) else k
        return r

    def jump_to_forward(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        n = self._node(ctx, rows)
        k = n["kind_name"]
        if k == "자재Lot":
            return {"cond": {"plant_seq": n.get("plant_seq"), "start_kind": "자재Lot", "start_value": n["key"].split("@")[0]}}
        if k not in ("용해번호", "식별표", "피스", "생산Lot", "WPS", "PWHT차지"):
            raise Invalid("정추적은 용해번호·자재 Lot·식별표·피스·생산 Lot·WPS·PWHT 차지에서 시작합니다.")
        c = {"plant_seq": n.get("plant_seq"), "start_kind": k, "start_value": n["key"]}
        if k == "WPS":
            wps, _, rev = n["key"].rpartition("R")
            c.update(start_value=wps, wps_rev=rev)
        return {"cond": c}

    def jump_to_backward(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        n = self._node(ctx, rows)
        if n["kind_name"] not in ("호기", "생산계획", "생산Lot", "이음"):
            raise Invalid("역추적은 호기·생산계획·생산 Lot·이음에서 시작합니다.")
        return {"cond": {"plant_seq": n.get("plant_seq"), "target_kind": n["kind_name"], "target_key": n["key"]}}

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        if not h.get("center_key"):
            raise Invalid("먼저 조회하십시오.")
        return {"cond": {"src": "계보도", **{k: h.get(k) for k in ("plant_seq", "center_kind", "center_key", "direction", "depth", "show_records")}}}

    def jump_to_source(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """고른 마디의 원본 화면: 이음 → 04-11, 피스 → 03-08, 식별표 → 03-07, 검사 → 05-09, 부적합 → 05-10, 생산 Lot → 03-10, 차지 → 04-15, 작업지시 → 02-03."""
        n = self._node(ctx, rows)
        k, key, plant = n["kind_name"], n["key"], n.get("plant_seq")
        table = {"이음": ("04-11", {"joint_no": key}), "피스": ("03-08", {"piece_no": key}), "식별표": ("03-07", {"tag_no": key}),
                 "검사": ("05-09", {"insp_no": key}), "부적합": ("05-10", {"ncr_no": key}), "생산Lot": ("03-10", {"lot_no": key}),
                 "PWHT차지": ("04-15", {"charge_no": key}), "작업지시": ("02-03", {"erp_wo_no": key})}
        if k not in table:
            raise Invalid("이 종류의 마디는 원본 화면이 없습니다.")
        pid, cond = table[k]
        return {"program_id": pid, "cond": {"plant_seq": plant, **cond}}
