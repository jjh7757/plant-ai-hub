"""06-05 추적결과출력 (MES 06 5.5절) — 출력 양식. 06-01·06-02·06-03의 [출력]과 06-04의 [출력]이 이 화면을 Jump로 연다(메뉴에는 없다).

화면은 출력 내용의 미리보기(머리·요약·구역별 행 수)와 [PDF] 버튼을 보인다. PDF 본문은 `print_api.py`가 만든다(주소와 규칙은 그 머리말).
- 출력 종류 `src`: 정추적·역추적·계보도·추적조사. 조회조건은 그 화면의 이름을 그대로 받는다(Jump가 채운다).
- 등급(규칙 ①): 결과에 든 호기 등급 중 가장 높은 것. 01 `can_view_doc(작업자, 등급, '관리화면')`가 `거부`면 403, `print`가 허용이 아니면(대외비 이상) 출력할 수 없다고 머리에 알린다.
- 이 화면은 읽기·출력 권한이 있어야 미리보기와 PDF를 연다. 06-04에서 만든 출력은 그 조사의 첨부(출처 `시스템생성`)로 남고 06-01·06-02의 출력은 남기지 않는다(규칙 ②).
"""

from __future__ import annotations

from urllib.parse import urlencode

from plant_common.errors import Invalid
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, screen

from ...sy.services import can_view_doc, code_name
from .. import survey_services as sv
from ..services import TrReject, trace_backward, trace_forward
from . import _common as c
from .s06_03 import graph_rows

PID = "06-05"
SRC_OPTIONS = [{"value": v, "label": v} for v in ("정추적", "역추적", "계보도", "추적조사")]
ECHO = ["plant_seq", "src", "case_seq", "start_kind", "start_value", "worker_seq", "wps_rev", "process", "date_from", "date_to", "pjt_no", "unit_no", "include_remain",
        "include_void", "target_kind", "target_key", "sub_lots", "all_repairs", "center_kind", "center_key", "direction", "depth", "show_records"]
PART_COLS = [F("part", "구역", readonly=True, width=160), F("row_cnt", "행 수", "int", readonly=True, width=70)]


@screen(PID)
class TracePrintScreen(Screen):
    module = "tr"
    name = "추적결과출력"
    kind = "조회"
    buttons = ["query"]
    cond = [
        c.plant_cond(),
        F("src", "출력 종류", "select", required=True, options=SRC_OPTIONS, default="정추적"),
        F("case_seq", "추적조사", "int", hidden=True),
        F("start_kind", "시작 구분"), F("start_value", "시작 값"), F("worker_seq", "용접사", "int", hidden=True), F("wps_rev", "WPS Rev"), F("process", "프로세스", "code", major="4501"),
        F("date_from", "기록 기간(부터)", "date"), F("date_to", "기록 기간(까지)", "date"), F("pjt_no", "프로젝트"), F("unit_no", "호기"),
        F("include_remain", "남은 자재 포함", "check", default=True), F("include_void", "취소·무효 포함", "check"),
        F("target_kind", "대상 구분"), F("target_key", "대상 값"), F("sub_lots", "하위 생산 Lot", "check", default=True), F("all_repairs", "보수 차수 모두", "check", default=True),
        F("center_kind", "중심 마디 구분"), F("center_key", "중심 마디 값"), F("direction", "방향"), F("depth", "깊이", "int"), F("show_records", "기록 간선", "check", default=True),
    ]
    head = Head(key=["head_key"], fields=[
        F("head_key", "키", hidden=True), F("title", "제목", readonly=True), F("cond_text", "조회조건", readonly=True), F("as_of", "색인 기준 시각", "datetime", readonly=True),
        F("printed_by", "출력한 사람", readonly=True), F("printed_at", "출력 일시", "datetime", readonly=True), F("grade", "등급", "code", major="1511", readonly=True),
        F("print_state", "출력 가능", readonly=True), F("summary", "요약", readonly=True), F("print_url", "PDF 주소", readonly=True),
    ])
    sheets = [Sheet(id="parts", label="출력 내용", key=["part"], columns=PART_COLS, editable=False, row_add=False, row_delete=False)]

    def _preview(self, ctx: ScreenContext, cond: dict) -> dict:
        from plant_common import clock

        s = ctx.session
        src = cond.get("src") or "정추적"
        c.need_read_plant(ctx, cond.get("plant_seq"))
        parts: list[tuple[str, int]] = []
        try:
            if src == "정추적":
                start, opts = c.forward_args(ctx, cond)
                res = trace_forward(start, opts, session=s)
                rows = c.forward_sheets(s, res)
                h = c.forward_head(s, start, res)
                parts = [("영향 목록", len(rows["impacts"]["rows"])), ("호기별 요약", len(rows["units"]["rows"])), ("남은 자재", len(rows["remains"]["rows"]))]
                title, ctext, as_of, summary, grade = "정추적 결과", f"{start['kind']} {start['key']}", h["as_of"], h["result_summary"], c.result_grade(s, res)
            elif src == "역추적":
                target, opts = c.backward_args(ctx, cond)
                res = trace_backward(target, opts, session=s)
                rows = c.backward_sheets(s, res)
                h = c.backward_head(s, target, res)
                parts = [("자재", len(rows["materials"]["rows"])), ("용접", len(rows["welds"]["rows"])), ("검사·부적합", len(rows["insps"]["rows"])),
                         ("PWHT", len(rows["pwht"]["rows"])), ("하위 품목", len(rows["subs"]["rows"]))]
                title, ctext, as_of, summary, grade = "역추적 결과", f"{target['kind']} {target['key']}", h["as_of"], h["result_summary"], c.result_grade(s, res)
            elif src == "계보도":
                from .. import trace_services as ts

                res = ts.graph(cond.get("center_kind") or "식별표", str(cond.get("center_key") or "").strip(), direction=cond.get("direction") or "둘 다",
                               depth=int(cond.get("depth") or 3), show_records=c.flag_default(cond, "show_records", True), plants=[cond["plant_seq"]], session=s)
                parts = [("마디", len(res["nodes"])), ("간선", len(res["edges"]))]
                title, ctext, as_of, summary, grade = "계보도", f"{cond.get('center_kind')} {cond.get('center_key')}", res["as_of"], f"마디 {len(res['nodes'])}개", c.result_grade(s, res)
            elif src == "추적조사":
                if not cond.get("case_seq"):
                    raise Invalid("추적조사를 고르십시오.")
                case = sv.case_get(int(cond["case_seq"]), session=s)
                c.need_read_plant(ctx, case.plant_seq)
                parts = [("영향 행과 조치", len(sv.items_of(case.case_seq, session=s)))]
                title, ctext, as_of, summary, grade = f"추적조사 {case.case_no}", f"{code_name(case.trigger, session=s)} · {case.start_key}", case.index_as_of, case.notice_text[:100], case.sec_grade
            else:
                raise Invalid("출력 종류를 고르십시오.")
        except TrReject as e:
            raise c.reject_to_invalid(e) from e
        v = can_view_doc(ctx.user, grade, "관리화면", session=s)
        state = "출력할 수 있습니다" if (v.result != "거부" and v.print) else ("열람 상한을 넘어 출력할 수 없습니다" if v.result == "거부" else "이 등급은 인쇄할 수 없습니다(보기 전용)")
        from ...sy.admin_services import user_names

        keep = {k: cond.get(k) for k in ECHO if cond.get(k) not in (None, "")}
        url = (f"/api/v1/mes/tr/cases/{cond['case_seq']}/print" if src == "추적조사" else "/api/v1/mes/tr/print?" + urlencode({**keep, "src": src}))
        head = {"head_key": "1", "title": title, "cond_text": ctext, "as_of": as_of, "printed_by": user_names(s, {ctx.user.user_seq}).get(ctx.user.user_seq) or ctx.user.user_id,
                "printed_at": clock.now(), "grade": grade, "print_state": state, "summary": summary, "print_url": url}
        return {"head": head, "sheets": {"parts": {"rows": [{"part": n, "row_cnt": k} for n, k in parts]}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return self._preview(ctx, cond)
