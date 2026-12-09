"""프로젝트완료/중단처리 (ERP 02 5.2절 S19, 4.2절, 9절) — 처리 화면. [완료처리]·[완료취소]·[중단처리]·[중단취소].

- 확정인 프로젝트만 완료·중단, 완료인 것만 완료취소, 중단인 것만 중단취소(상태는 확정으로 돌아간다). 확정권한(8.2절)이 있어야 한다.
- 처리일(취소는 처리했던 날)이 속한 달이 프로젝트마감이면 막는다.
- 완료처리는 IF-PMS-03을 바로 보내 응답을 기다린다. PMS가 거부하면(`GATE_OPEN` 열린 게이트, `APPROVAL_PENDING` 승인 중인 실적)
  또는 연결하지 못하면 완료하지 않고 사유를 돌려준다. 중단·취소는 대기열로 보낸다(연동 계약 4.2·5.2절).
- 완료 때 미결 내역(미출고 요청·미발행 청구·미납품)이 있으면 `미결 확인`을 켜야 계속한다(4.2절).
- 고른 프로젝트마다 따로 처리한다. 못 한 프로젝트가 있어도 나머지는 처리하고, 모두 못 하면 409로 사유를 돌려준다.
"""

from __future__ import annotations

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ...sy.services import check_confirm
from .. import project_services as ps
from ..project_services import PmsRejected
from .FrmWPJProjectList import COND, fill_rows

DONE_COND = list(COND) + [F("dom_exp_cd", "내외구분", "code", major="1103")]  # 진행구분은 확정·완료·중단만 나온다(조회 처리가 거른다)
COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("rev", "차수", readonly=True, hidden=True),
    F("status_cd", "진행구분", "code", major="7003", readonly=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", readonly=True),
    F("pjt_name", "프로젝트명", readonly=True, width=240),
    F("pjt_no", "프로젝트번호", readonly=True, width=140),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True),
    F("cust_seq", "매출처", "help", help="cust", readonly=True),
    F("pjt_amt", "프로젝트금액", "price", readonly=True, amount=True),
    F("done_date", "처리일", "date", readonly=True),
    F("done_by", "처리자", "help", help="emp", readonly=True),
    F("done_note", "설명", readonly=True, width=240),
    F("open_text", "미결 내역", readonly=True, width=260),
]
_DONE_PARAMS = [F("done_date", "처리일", "date", required=True, default="today"),
                F("done_by", "처리자", "help", help="emp", required=True, default="my_emp"), F("done_note", "설명")]


@screen("FrmWPJProjectDone")
class ProjectDoneScreen(Screen):
    name = "프로젝트완료/중단처리"
    kind = "처리"
    cond = DONE_COND
    actions = [
        Action(id="done", label="완료처리", need="rw", scope="rows",
               params=_DONE_PARAMS + [F("force", "미결 확인(미결 내역이 있어도 완료)", "check")]),
        Action(id="undo_done", label="완료취소", need="rw", scope="rows", ask="고른 프로젝트의 완료를 취소하시겠습니까?"),
        Action(id="stop", label="중단처리", need="rw", scope="rows", params=_DONE_PARAMS),
        Action(id="undo_stop", label="중단취소", need="rw", scope="rows", ask="고른 프로젝트의 중단을 취소하시겠습니까?"),
    ]
    sheets = [Sheet(id="sheet1", label="프로젝트", key=["pjt_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for p in ps.filter_projects(s, ctx.user, cond, statuses=("확정", "완료", "중단")):
            r = {f.name: getattr(p, f.name, None) for f in COLS}
            r["open_text"] = ps.open_text(ps.open_counts(s, p))
            rows.append(r)
        return {"head": None, "sheets": {"sheet1": {"rows": fill_rows(s, rows)}}}

    def _run(self, ctx: ScreenContext, rows: list[dict], action: str, params: dict) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("처리할 프로젝트를 고르십시오.")
        check_confirm("프로젝트", ctx.user, cancel=action.endswith("취소"), session=s)
        done, failed, warns = [], [], []
        for r in rows:
            p = ps.get_current(s, int(r["pjt_seq"]), ctx.user)
            try:
                w = ps.process_done(s, p, action, done_date=params.get("done_date") or clock.today(), done_by=params.get("done_by"),
                                    note=params.get("done_note"), user=ctx.user, force=bool(params.get("force")))
            except (Conflict, PmsRejected) as e:
                failed.append(f"{p.pjt_no}: {e.message if isinstance(e, Conflict) else e}")
                continue
            done.append(p.pjt_no)
            if w:
                warns.append(f"{p.pjt_no}: {w}")
        if failed and not done:
            raise Conflict(f"{action}하지 못했습니다. " + " / ".join(failed))
        msg = f"{len(done)}건을 {action}했습니다."
        if failed:
            msg += f" {len(failed)}건은 하지 못했습니다. " + " / ".join(failed)
        if warns:
            msg += " PMS 경고: " + " / ".join(warns)
        return {"message": msg, "result": {"done": done, "failed": failed, "warnings": warns}}

    def action_done(self, ctx, key, rows, params):
        return self._run(ctx, rows, "완료처리", params)

    def action_undo_done(self, ctx, key, rows, params):
        return self._run(ctx, rows, "완료취소", params)

    def action_stop(self, ctx, key, rows, params):
        return self._run(ctx, rows, "중단처리", params)

    def action_undo_stop(self, ctx, key, rows, params):
        return self._run(ctx, rows, "중단취소", params)


_ = code_name
