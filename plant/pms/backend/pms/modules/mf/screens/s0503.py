"""05-03 모듈 상세 (설계서 05 5.3절, 8.3절) — 05-01에서 여는 창. 머리와 탭 `모듈정보`·`하위 작업`·`NCR`·`조달 자재`.

- 모듈정보: 모듈 번호·모듈명·호기·대표 담당자는 읽기 전용(02 작업에서 온다), **모듈 구분·ERP 품번·ERP 품명·공정흐름 메모·메모**만 입력이다. 저장은 `MF_EDIT`(PM·PL)만(403).
  같은 프로젝트의 다른 모듈에 같은 ERP 품번을 적으면 저장은 되고 메시지로 경고한다. 낙관적 잠금은 머리의 `updated_at`(409).
- 탭 `히스토리`(01 변경 이력 공용 기능)는 PMS 01에 그 기능이 없어 만들지 않았다(05 12절).
"""

from __future__ import annotations

from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....screenbase import PmsScreen
from .. import detail_view as dv
from .. import module as module_mod
from ..models import MfModule
from .s0504 import NCR_COLS

HEAD = [
    F("module_seq", "모듈", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("task_seq", "작업", "int", hidden=True),
    F("module_no", "모듈 번호", readonly=True), F("module_name", "모듈명", readonly=True), F("pjt_no", "프로젝트번호", readonly=True),
    F("erp_unit_no", "호기번호", readonly=True), F("unit_name", "호기(설비)", readonly=True), F("status", "작업 상태", readonly=True),
    F("module_text", "하위 작업(완료/전체)", readonly=True), F("module_kind_cd", "모듈 구분", "code", major="5001"), F("erp_item_no", "ERP 품번"),
    F("erp_item_name", "ERP 품명"), F("route_memo", "공정흐름 메모"), F("main_assignee_name", "대표 담당자", readonly=True), F("memo", "메모", "textarea"),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
INFO = ["module_no", "module_name", "erp_unit_no", "module_kind_cd", "erp_item_no", "erp_item_name", "route_memo", "main_assignee_name", "memo"]
INPUTS = ("module_kind_cd", "erp_item_no", "erp_item_name", "route_memo", "memo")
SUB = [F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True), F("task_label", "작업순서 · 작업명", readonly=True, width=240),
       F("proc_name", "작업 종류", readonly=True, width=70), F("status", "상태", readonly=True, width=70), F("plan_from", "계획시작", "date", readonly=True, width=90),
       F("plan_to", "계획완료", "date", readonly=True, width=90), F("act_to", "실적완료", "date", readonly=True, width=90),
       F("done_rate", "완료율", "rate", readonly=True, width=60), F("assignee_name", "담당자", readonly=True, width=80)]
MAT = [F("mat_seq", "자재", "int", hidden=True), F("item_name", "품명", readonly=True, width=160), F("item_no", "품번", readonly=True, width=110),
       F("stage", "진행 단계", readonly=True, width=70), F("cur_due_date", "현재 납품예정일", "date", readonly=True, width=100),
       F("erp_delay_days", "지연 일수(ERP)", "int", readonly=True, width=90), F("alert_level", "경고", "int", readonly=True, width=50)]


def _sheet(sid, label, key, cols, **kw):
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False, **kw)


@screen("05-03")
class ModuleDetailScreen(PmsScreen):
    module = "mf"
    menu_cd = ("MFG02", "PIN12")
    in_menu = False
    name = "모듈 상세"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("module_seq", "모듈", "int")]
    head = Head(key=["module_seq"], fields=HEAD)
    tabs = [Tab(id="info", label="모듈정보", blocks=[], head_fields=INFO), Tab(id="subtasks", label="하위 작업", blocks=["subtasks"]),
            Tab(id="ncr", label="NCR", blocks=["ncr"]), Tab(id="mats", label="조달 자재", blocks=["mats"])]
    sheets = [_sheet("subtasks", "하위 작업", "task_seq", SUB, dblclick_jump="open_task"), _sheet("ncr", "NCR", "ncr_seq", NCR_COLS, dblclick_jump="open_ncr"),
              _sheet("mats", "조달 자재", "mat_seq", MAT)]
    jumps = [Jump(id="open_task", label="작업 상세", target="02-07", from_="subtasks"), Jump(id="open_ncr", label="NCR 상세", target="05-05", from_="ncr")]

    def _load(self, s, seq) -> MfModule:
        m = s.get(MfModule, int(seq)) if seq else None
        if m is None or m.is_deleted:
            raise NotFound("모듈을 찾을 수 없습니다.")
        return m

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("module_seq") or cond.get("module_seq")
        if not seq:
            raise Invalid("모듈을 정해야 합니다.")
        m = self._load(s, seq)
        self.require_project(ctx, m.pjt_seq, "MF_VIEW")
        return {"head": dv.module_head(s, m), "sheets": {"subtasks": {"rows": dv.module_subtask_rows(s, m)}, "ncr": {"rows": dv.module_ncr_rows(s, m)},
                                                         "mats": {"rows": dv.module_mat_rows(s, m)}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        m = self._load(s, h.get("module_seq"))
        self.require_project(ctx, m.pjt_seq, "MF_EDIT")
        check_updated_at(m, h.get("updated_at"))
        res = module_mod.save_info(s, module_seq=m.module_seq, values={k: h[k] for k in INPUTS if k in h})
        msg = "저장했습니다." if res["changed"] else "바뀐 내용이 없습니다."
        return {"key": {"module_seq": m.module_seq}, "message": msg + "".join(f" {w}" for w in res["warnings"])}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업을 고르십시오.")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"]}}

    def jump_open_ncr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("ncr_seq"):
            raise Invalid("NCR을 고르십시오.")
        return {"program_id": "05-05", "key": {"ncr_seq": rows[0]["ncr_seq"]}}
