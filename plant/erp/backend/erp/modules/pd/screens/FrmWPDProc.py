"""공정등록 (ERP 04 5.1.1절) — 시트만 있는 입력 화면.

- 시트: 공정코드*, 공정명*, 공정약명, 공정검사여부, 최종공정여부(기본값), 공정설명, 순서, 사용여부.
- 규칙: 공정코드는 회사 안에서 유일하다. 공정이 흐름유형·작업지시·작업실적·검사에 쓰였으면 지우지 않고 사용여부를 끈다(삭제 거절).
  공정별검사항목이 있는 공정은 공정검사여부를 끌 수 없다(5.2.2절 "공정검사여부가 꺼진 공정은 고를 수 없다"와 맞춘 [자체]).
- 저장하면 IF-MES-01 `processes` 묶음을 대기열에 쌓는다(공정 하나가 한 행). 지운 공정은 보낸 적이 있을 때만 `deleted`로 보낸다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ..interfaces.master import enqueue_deleted, enqueue_proc
from ..models import PdProc
from ..services import used_in

COLS = [
    F("proc_seq", "공정", "int", hidden=True),
    F("proc_cd", "공정코드", required=True, key_edit=True, width=90),
    F("proc_name", "공정명", required=True, width=160),
    F("proc_abbr", "공정약명", width=90),
    F("is_proc_insp", "공정검사여부", "check", default=False, width=90),
    F("is_last_default", "최종공정여부", "check", default=False, width=90),
    F("remark", "공정설명", width=240),
    F("sort_no", "순서", "int", width=60),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPDProc")
class ProcScreen(Screen):
    name = "공정등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]  # 5.1.1절 버튼: 신규, 조회, 저장, 행삭제
    cond = [F("proc_name", "공정명"),
            F("use_yn", "사용여부", "select", options=[{"value": "1", "label": "사용"}, {"value": "0", "label": "미사용"}])]
    sheets = [Sheet(id="sheet1", label="공정", key=["proc_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pd_proc"], key="proc_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(PdProc).order_by(PdProc.sort_no, PdProc.proc_cd)
        if cond.get("proc_name"):
            q = q.where(PdProc.proc_name.contains(cond["proc_name"]))
        if cond.get("use_yn") not in (None, ""):
            q = q.where(PdProc.use_yn == (str(cond["use_yn"]) in ("1", "True", "true")))
        rows = [{c.name: getattr(p, c.name) for c in COLS} for p in ctx.session.scalars(q)]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen: set[str] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") == "A" and row.get("proc_cd"):
                cd = str(row["proc_cd"]).strip()
                if cd in seen or s.scalars(select(PdProc.proc_seq).where(PdProc.proc_cd == cd)).first() is not None:
                    errs.add("sheet1", i, "proc_cd", f"공정코드 {cd}가 이미 있습니다.")
                seen.add(cd)
            if row.get("_state") == "U" and "is_proc_insp" in row and not row["is_proc_insp"]:
                p = s.get(PdProc, row.get("proc_seq"))
                if p is not None and p.is_proc_insp and used_in(s, "proc_seq", p.proc_seq, only=("qc_proc_insp_item",)):
                    errs.add("sheet1", i, "is_proc_insp",
                             f"공정 {p.proc_cd}에 공정별검사항목이 있어 공정검사여부를 끌 수 없습니다. 먼저 검사항목을 지우십시오.")

        def before_delete(p: PdProc, i: int) -> None:
            used = used_in(s, "proc_seq", p.proc_seq)
            if used:
                raise Conflict(f"공정 {p.proc_cd}은(는) {used}에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            enqueue_deleted(s, "processes", p.proc_cd, {"proc_cd": p.proc_cd}, src=("pd_proc", p.proc_seq))

        saved = save_rows(s, PdProc, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["proc_seq"],
                          validate=validate, before_delete=before_delete)
        for p in saved:
            enqueue_proc(s, p)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
