"""06-02 역추적 (MES 06 5.2절, 7.5절) — 조회 화면. 호기·생산계획·생산 Lot·이음에서 시작해 **아래(재료) 쪽**으로 모재(피스·식별표·Lot·용해번호·성적서), 용접(용접사·WPS·
용접재료), 검사·부적합, PWHT 차지, 하위 품목(생산 Lot 사슬)을 모은다.

- 시트 `materials`(자재)·`welds`(용접)·`insps`(검사·부적합)·`pwht`·`subs`(하위 품목). 색인으로 대상 범위를 찾고, 성적서 묶음·대조 결과·패스의 WPQ·실적번호는 원본 처리
  (03 `mt_tag_get`·04 `joint_lineage`)로 채운다(7.5절 5번).
- 호기 대상은 그 호기의 생산계획 모두를 시작으로 삼는다. 데이터 권한(공장)은 06-01과 같다(읽기 공장이 아니면 403).
- Jump 인자: 05-10 [역추적]의 `target_kind`·`target_key`(이음번호)로 열면 바로 조회한다.
- [원본으로 다시 보기]는 자재 탭에서 고른 마디 하나를 원본 행으로 다시 읽는다(06-01과 같다).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from .. import trace_services as ts
from ..services import TrReject, trace_backward
from ._common import (INSP_COLS, MAT_COLS, PWHT_COLS, SUB_COLS, TARGET_OPTIONS, WELD_COLS, backward_args, backward_head, backward_sheets, plant_cond,
                      read_plants, reject_to_invalid)
from .s06_01 import check_export_limit

PID = "06-02"
ECHO = ["plant_seq", "target_kind", "target_key", "sub_lots", "all_repairs", "include_void"]


@screen(PID)
class BackwardTraceScreen(Screen):
    module = "tr"
    name = "역추적"
    kind = "조회"
    buttons = ["query", "excel"]
    actions = [Action(id="verify", label="원본으로 다시 보기", need="read", scope="rows")]
    jumps = [
        Jump(id="to_graph", label="계보도", target="06-03", **{"from": "head"}),
        Jump(id="to_print", label="출력", target="06-05", **{"from": "head"}),
        Jump(id="to_forward", label="정추적", target="06-01", **{"from": "materials"}),
        Jump(id="to_joints", label="이음현황조회", target="04-11", **{"from": "head"}),
        Jump(id="to_welds", label="용접기록조회", target="04-12", **{"from": "welds"}),
        Jump(id="to_insps", label="검사결과조회", target="05-09", **{"from": "head"}),
        Jump(id="to_ncr", label="부적합관리", target="05-10", **{"from": "insps"}),
        Jump(id="to_qual", label="용접사자격현황", target="04-05", **{"from": "head"}),
        Jump(id="to_book", label="데이터북조립", target="06-08", **{"from": "head"}),
    ]
    cond = [
        plant_cond(),
        F("target_kind", "대상 구분", "select", required=True, options=TARGET_OPTIONS, default="이음"),
        F("target_key", "대상 값", required=True),
        F("sub_lots", "하위 생산 Lot까지", "check", default=True),
        F("all_repairs", "보수 차수 모두", "check", default=True),
        F("include_void", "취소·무효 포함", "check"),
    ]
    head = Head(key=["head_key"], fields=[
        F("head_key", "키", hidden=True),
        F("as_of", "색인 기준 시각", "datetime", readonly=True),
        F("target_summary", "대상 요약", readonly=True),
        F("result_summary", "결과 요약", readonly=True),
        F("warning", "경고", readonly=True),
        F("plant_seq", "공장", "int", hidden=True), F("target_kind", "대상 구분", hidden=True), F("target_key", "대상 값", hidden=True),
        F("sub_lots", "하위 Lot", "check", hidden=True), F("all_repairs", "보수 차수", "check", hidden=True), F("include_void", "무효 포함", "check", hidden=True),
        F("unit_no", "호기", hidden=True), F("joint_no", "이음", hidden=True),
    ])
    tabs = [Tab(id="t_mat", label="자재", blocks=["materials"]), Tab(id="t_weld", label="용접", blocks=["welds"]),
            Tab(id="t_insp", label="검사·부적합", blocks=["insps"]), Tab(id="t_pwht", label="PWHT", blocks=["pwht"]),
            Tab(id="t_sub", label="하위 품목", blocks=["subs"])]
    sheets = [
        Sheet(id="materials", label="자재", key=["node_seq", "owner_no", "role"], columns=MAT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="welds", label="용접", key=["joint_no", "repair_rev", "pass_no"], columns=WELD_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="insps", label="검사·부적합", key=["row_kind", "no", "owner_no"], columns=INSP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="pwht", label="PWHT", key=["charge_no"], columns=PWHT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="subs", label="하위 품목", key=["lot_no"], columns=SUB_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------------------------------------------------------------- 조회
    def _run(self, ctx: ScreenContext, cond: dict) -> dict:
        s = ctx.session
        target, opts = backward_args(ctx, cond)
        try:
            res = trace_backward(target, opts, session=s)
        except TrReject as e:
            raise reject_to_invalid(e) from e
        head = {"head_key": "1", **backward_head(s, target, res)}
        head.update({k: cond.get(k) for k in ECHO})
        t = res["target"] or {}
        head["unit_no"] = t.get("key") if t.get("kind") == "호기" else t.get("unit_no")
        head["joint_no"] = t.get("key") if t.get("kind") == "이음" else None
        return {"head": head, "sheets": backward_sheets(s, res)}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return self._run(ctx, cond)

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        res = self._run(ctx, cond)
        check_export_limit(ctx, res["sheets"])
        return res

    def action_verify(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows or not rows[0].get("node_seq"):
            raise Invalid("자재 탭에서 마디를 먼저 고르십시오.")
        r = ts.verify_node(int(rows[0]["node_seq"]), plants=read_plants(ctx), session=ctx.session)
        if r["note"]:
            return {"message": r["note"], "result": r}
        if r["ok"]:
            return {"message": f"{r['key']}: 원본과 같습니다.", "result": r}
        return {"message": f"{r['key']}: 원본과 다른 곳이 {len(r['diffs'])}군데 있습니다(색인 차이에 남겼습니다).", "result": r}

    # ---------------------------------------------------------------- Jump
    @staticmethod
    def _head(rows: list[dict]) -> dict:
        if not rows or not rows[0].get("target_key"):
            raise Invalid("먼저 조회하십시오.")
        return rows[0]

    def jump_to_graph(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = self._head(rows)
        return {"cond": {"plant_seq": h["plant_seq"], "center_kind": h["target_kind"], "center_key": h["target_key"], "direction": "아래로"}}

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = self._head(rows)
        return {"cond": {"src": "역추적", **{k: h.get(k) for k in ECHO}}}

    def jump_to_forward(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("자재 탭에서 행을 먼저 고르십시오.")
        m = rows[0]
        if m.get("piece_no"):
            return {"cond": {"plant_seq": m.get("plant_seq"), "start_kind": "피스", "start_value": m["piece_no"]}}
        if m.get("tag_no"):
            return {"cond": {"plant_seq": m.get("plant_seq"), "start_kind": "식별표", "start_value": m["tag_no"]}}
        if m.get("heat_no"):
            return {"cond": {"plant_seq": m.get("plant_seq"), "start_kind": "용해번호", "start_value": m["heat_no"]}}
        raise Invalid("자재 마디가 있는 행을 고르십시오.")

    def jump_to_joints(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = self._head(rows)
        c = {"plant_seq": h["plant_seq"]}
        if h.get("joint_no"):
            c["joint_no"] = h["joint_no"]
        elif h.get("unit_no"):
            c["unit_no"] = h["unit_no"]
        return {"cond": c}

    def jump_to_welds(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("joint_no"):
            raise Invalid("용접 탭에서 행을 먼저 고르십시오.")
        return {"cond": {"joint_no": rows[0]["joint_no"]}}

    def jump_to_insps(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = self._head(rows)
        c = {"plant_seq": h["plant_seq"]}
        if h.get("unit_no"):
            c["unit_no"] = h["unit_no"]
        return {"cond": c}

    def jump_to_ncr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("row_kind") != "부적합":
            raise Invalid("검사·부적합 탭에서 부적합 행을 먼저 고르십시오.")
        return {"cond": {"ncr_no": rows[0]["no"]}}

    def jump_to_qual(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = self._head(rows)
        return {"cond": {"plant_seq": h["plant_seq"]}}

    def jump_to_book(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = self._head(rows)
        if not h.get("unit_no"):
            raise Invalid("호기를 알 수 없는 대상입니다.")
        return {"cond": {"plant_seq": h["plant_seq"], "unit_no": h["unit_no"]}}
