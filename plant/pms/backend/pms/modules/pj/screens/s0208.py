"""02-08 템플릿에서 WBS 만들기 (설계서 02 5.3절 02-08, 7.7·7.8절) — 02-06의 창. 메뉴 `PIN04`. PM만 연다.

창 항목이 여럿(템플릿·시작일·STAGE 체크 목록·호기 체크 목록·부서별 담당자 표·미리보기)이라 입력 창 하나(`Action.params`)로는 안 되어 **따로 화면**(`kind="입력"`)으로 만들었다
(구현 안내 2절 마지막 줄). 02-06의 [템플릿에서 만들기] Jump(`to_template`)가 `{cond: {pjt_seq}}`로 연다. 12절 참고.

## 조회  요청 `{cond: {pjt_seq(필수), tmpl_seq?, start_date?}}`

| 응답 | 뜻 |
|---|---|
| `head` | `{pjt_seq, tmpl_seq, start_date, rebuild, mode("만들기"\\|"다시 만들기"), can_create, reason, templates[{tmpl_seq, tmpl_name, ver, type_name, task_count, expand_count, is_default}], preview{row_count, unit_count, plan_from, plan_to, error}}}` |
| 시트 `stages` | 템플릿의 표준 STAGE. `use`(체크; 기본 = 프로젝트유형의 STAGE 선택, 유형에 선택이 없으면 모두), 순서·STAGE·게이트·템플릿 행 수 |
| 시트 `units` | 05 호기 목록. `use`(기본 모두), 호기번호·호기품명·납품예정일 |
| 시트 `assignees` | 부서별 기본 담당자 `{dept_seq, user_seq}`(기본 비움. 행 추가·삭제 가능, 템플릿 행에 있는 담당 부서가 미리 들어 있다) |
| 시트 `ship` | 미리보기: 호기별 출하 마일스톤 예상일과 납품예정일 `{unit_seq, erp_unit_no, plan_to, due_date, late_days, late_text("n일 늦음", 빨간 줄)}` |

기본 템플릿 = 프로젝트유형의 기본 템플릿(`pj_type.default_tmpl_seq`), 없으면 그 유형의 `사용` 템플릿 중 첫 번째. 템플릿 시작일 기본 = ERP 계획기간 시작일.

## 만들기 `POST …/save` (또는 액션 `create`)

요청 `{head: {pjt_seq, tmpl_seq, start_date, rebuild, session_id}, sheets: {stages: [{stage_seq, use}], units: [{unit_seq, use}], assignees: [{dept_seq, user_seq}]}}`.
`session_id`는 02-06 창이 쓸 값을 넣어 두면 만든 뒤 그 창이 잠금을 그대로 이어 받는다(끝나면 편집 잠금을 쥔 채 02-06을 연다). `rebuild`는 [다시 만들기].
오류: 403(PM 아님), 409 `wbs_exists`·`rebuild_blocked`·`delete_blocked`·`locked`·`project_closed`, 422(STAGE·호기·담당자). 응답 `{key: {pjt_seq}, message}`. 액션 `create`는 같은 일을 `params`로 하고 `result`에 엔진 출력 전체를 준다.

## 액션 `preview` (미리보기)

params `tmpl_seq`·`start_date`·`stage_seqs`(쉼표로 이은 `stage_seq`)·`unit_seqs` → `result` = `preview_template` 출력 + 호기별 `late_text`. 아무것도 쓰지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, FieldError, Invalid
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ..common import load_tasks, mf_units, project_of, root_of
from ..inner import PJT_COND
from ..models import PjType, WbStage, WbTemplate, WbTemplateTask, WbTypeStage
from ..template import create_wbs_from_template, preview_template
from ..wbsview import my_access

HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("tmpl_seq", "템플릿", "int", required=True),
    F("start_date", "템플릿 시작일", "date", required=True),
    F("rebuild", "다시 만들기", "check", hidden=True),
    F("session_id", "편집 창 식별자", hidden=True),
    F("mode", "방식", readonly=True),
]
STAGE_COLS = [
    F("stage_seq", "STAGE", "int", hidden=True), F("use", "사용", "check", width=50), F("stage_order", "순서", "int", readonly=True, width=50),
    F("stage_name", "STAGE", readonly=True, width=120), F("gate", "게이트", readonly=True, width=160), F("row_count", "템플릿 행 수", "int", readonly=True, width=80),
]
UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True), F("use", "사용", "check", width=50), F("erp_unit_no", "호기번호", readonly=True, width=90),
    F("unit_name", "호기품명", readonly=True, width=160), F("due_date", "납품예정일", "date", readonly=True, width=100),
]
ASSIGN_COLS = [F("dept_seq", "담당 부서", "help", help="dept", width=140), F("user_seq", "담당자", "help", help="user", width=120)]
SHIP_COLS = [
    F("unit_seq", "호기", "int", hidden=True), F("erp_unit_no", "호기번호", readonly=True), F("plan_to", "출하 마일스톤 예상일", "date", readonly=True),
    F("due_date", "납품예정일", "date", readonly=True), F("late_days", "늦은 일수", "int", readonly=True), F("late_text", "비교", readonly=True),
]
PARAMS = [F("tmpl_seq", "템플릿", "int", required=True), F("start_date", "템플릿 시작일", "date", required=True),
          F("stage_seqs", "쓸 STAGE(쉼표)", required=True), F("unit_seqs", "펼칠 호기(쉼표)")]


def _ints(v) -> list[int]:
    if v is None or v == "":
        return []
    if isinstance(v, (list, tuple)):
        return [int(x) for x in v]
    return [int(x) for x in str(v).split(",") if x.strip()]


def _late(rows: list[dict]) -> list[dict]:
    for r in rows:
        r["late_text"] = f"{r['late_days']}일 늦음" if r.get("late_days") else ("납기 이내" if r.get("due_date") else "")
    return rows


@screen("02-08")
class TemplateWbsScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN04"
    name = "템플릿에서 WBS 만들기"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [PJT_COND, F("tmpl_seq", "템플릿", "int"), F("start_date", "템플릿 시작일", "date")]
    head = Head(key=["pjt_seq"], fields=HEAD_FIELDS)
    sheets = [
        Sheet(id="stages", label="쓸 STAGE", key=["stage_seq"], columns=STAGE_COLS, editable=True, row_add=False, row_delete=False),
        Sheet(id="units", label="펼칠 호기", key=["unit_seq"], columns=UNIT_COLS, editable=True, row_add=False, row_delete=False),
        Sheet(id="assignees", label="부서별 기본 담당자", key=["dept_seq"], columns=ASSIGN_COLS, editable=True, row_add=True, row_delete=True),
        Sheet(id="ship", label="미리보기", key=["unit_seq"], columns=SHIP_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="preview", label="미리보기", need="read", scope="doc", params=PARAMS),
        Action(id="create", label="만들기", need="rw", scope="doc",
               params=PARAMS + [F("dept_assignees", "부서별 담당자(부서:사용자,…)"), F("rebuild", "다시 만들기", "check"), F("session_id", "편집 창 식별자")]),
    ]

    # ---------------------------------------------------------------- 조회
    def _need_pm(self, ctx: ScreenContext, pjt_seq: int):
        from plant_common.errors import Forbidden

        s = ctx.session
        self.require_project(ctx, pjt_seq, "WB_EDIT")
        p = project_of(s, pjt_seq)
        acc = my_access(s, p, ctx.user.user_seq)
        if not acc["is_pm"]:
            raise Forbidden("템플릿에서 WBS를 만드는 것은 프로젝트 PM만 할 수 있습니다.")
        return p, acc

    def _templates(self, s: Session, p) -> list[dict]:
        used = code("2011", "사용", session=s)
        ptype = s.get(PjType, p.type_seq) if p.type_seq else None
        types = {t.type_seq: t.type_name for t in s.scalars(select(PjType))}
        out = []
        for t in s.scalars(select(WbTemplate).where(WbTemplate.status_cd == used).order_by(WbTemplate.tmpl_name, WbTemplate.ver)):
            out.append({"tmpl_seq": t.tmpl_seq, "tmpl_name": t.tmpl_name, "ver": t.ver, "type_seq": t.type_seq, "type_name": types.get(t.type_seq),
                        "task_count": t.task_count, "expand_count": t.expand_count,
                        "is_default": bool(ptype is not None and ptype.default_tmpl_seq == t.tmpl_seq)})
        # 프로젝트유형이 같은 템플릿을 앞에 둔다
        out.sort(key=lambda r: (not r["is_default"], r["type_seq"] != p.type_seq))
        return out

    def _stage_rows(self, s: Session, p, tmpl_seq: int | None) -> list[dict]:
        if tmpl_seq is None:
            return []
        rows = list(s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == tmpl_seq)))
        kids: dict[int | None, list[WbTemplateTask]] = {}
        for r in rows:
            kids.setdefault(r.parent_tt_seq, []).append(r)

        def count(r: WbTemplateTask) -> int:
            return 1 + sum(count(k) for k in kids.get(r.tt_seq, []))

        stage_t = code("2004", "STAGE", session=s)
        picked = set(s.scalars(select(WbTypeStage.stage_seq).where(WbTypeStage.type_seq == p.type_seq))) if p.type_seq else set()
        stages = {x.stage_seq: x for x in s.scalars(select(WbStage))}
        out = []
        for r in kids.get(None, []):
            if r.task_type_cd != stage_t or r.stage_seq not in stages:
                continue
            st = stages[r.stage_seq]
            out.append({"stage_seq": st.stage_seq, "use": (st.stage_seq in picked) if picked else True, "stage_order": st.stage_order,
                        "stage_name": st.stage_name, "gate": f"{st.gate_code} {st.gate_name}", "row_count": count(r)})
        out.sort(key=lambda x: x["stage_order"])
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        p, acc = self._need_pm(ctx, pjt_seq)
        tasks = load_tasks(s, pjt_seq)
        existing = [t for t in tasks if t.parent_seq is not None]
        from ..models import WbBaseline

        has_bl = s.scalar(select(WbBaseline.bl_seq).where(WbBaseline.pjt_seq == pjt_seq).limit(1)) is not None
        has_actual = any(t.act_from is not None or (t.done_rate or 0) > 0 for t in existing if t.is_leaf)
        reason = None
        if acc["closed"]:
            reason = "홀드·종료된 프로젝트는 편집할 수 없습니다."
        elif existing and (has_bl or has_actual):
            reason = "기준선이나 실적이 있으면 다시 만들 수 없습니다."
        templates = self._templates(s, p)
        tmpl_seq = int(cond["tmpl_seq"]) if cond.get("tmpl_seq") else (templates[0]["tmpl_seq"] if templates else None)
        root = root_of(tasks)
        start = cond.get("start_date") or p.erp_plan_from or (root.plan_from if root else None) or clock.today()
        stage_rows = self._stage_rows(s, p, tmpl_seq)
        units = mf_units(s, pjt_seq)
        unit_rows = [{"unit_seq": u["unit_seq"], "use": True, "erp_unit_no": u.get("erp_unit_no"), "unit_name": u.get("unit_name"),
                      "due_date": u.get("due_date")} for u in units]
        dept_rows: list[dict] = []
        if tmpl_seq is not None:
            depts = sorted({r for r in s.scalars(select(WbTemplateTask.dept_seq).where(WbTemplateTask.tmpl_seq == tmpl_seq)) if r})
            dept_rows = fill_help(s, [{"dept_seq": d, "user_seq": None} for d in depts], "dept_seq", "dept")
            fill_help(s, dept_rows, "user_seq", "user")
        preview: dict = {"row_count": 0, "unit_count": 0, "plan_from": None, "plan_to": None, "error": None}
        ship: list[dict] = []
        if tmpl_seq is not None and reason is None:
            chosen = [r["stage_seq"] for r in stage_rows if r["use"]]
            if chosen:
                try:
                    pv = preview_template(s, pjt_seq=pjt_seq, tmpl_seq=tmpl_seq, stage_seqs=chosen, start_date=start,
                                          unit_seqs=[u["unit_seq"] for u in units])
                    ship = _late([{**x, "erp_unit_no": next((u.get("erp_unit_no") for u in units if u["unit_seq"] == x["unit_seq"]), None)} for x in pv["ship"]])
                    preview.update({k: pv[k] for k in ("row_count", "unit_count", "plan_from", "plan_to")})
                except (Invalid, Conflict) as e:
                    preview["error"] = e.message
        head = {"pjt_seq": pjt_seq, "tmpl_seq": tmpl_seq, "start_date": start, "rebuild": bool(existing), "mode": "다시 만들기" if existing else "만들기",
                "can_create": reason is None, "reason": reason, "templates": templates, "preview": preview}
        return {"head": head, "sheets": {"stages": {"rows": stage_rows}, "units": {"rows": unit_rows}, "assignees": {"rows": dept_rows},
                                         "ship": {"rows": ship}}}

    # ---------------------------------------------------------------- 만들기·미리보기
    def _create(self, ctx: ScreenContext, *, pjt_seq: int, tmpl_seq, start_date, stage_seqs, unit_seqs, dept_assignees, rebuild, session_id) -> dict:
        s = ctx.session
        self._need_pm(ctx, pjt_seq)
        if not tmpl_seq:
            raise Invalid("템플릿을 고르십시오.")
        return create_wbs_from_template(s, pjt_seq=pjt_seq, tmpl_seq=int(tmpl_seq), stage_seqs=stage_seqs, start_date=start_date, unit_seqs=unit_seqs,
                                        user_seq=ctx.user.user_seq, dept_assignees=dept_assignees, rebuild=bool(rebuild), session_id=session_id or None)

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        h = head or {}
        pjt_seq = int(h.get("pjt_seq") or 0)
        stage_seqs = [int(r["stage_seq"]) for r in sheets.get("stages", []) if r.get("use") and r.get("stage_seq")]
        unit_seqs = [int(r["unit_seq"]) for r in sheets.get("units", []) if r.get("use") and r.get("unit_seq")]
        assign: dict[int, int] = {}
        for i, r in enumerate(sheets.get("assignees", [])):
            if r.get("_state") == "D" or not r.get("user_seq") or not r.get("dept_seq"):
                continue
            if int(r["dept_seq"]) in assign:
                raise Invalid("같은 부서가 두 번 있습니다.", [FieldError("assignees", i, "dept_seq", "같은 부서가 두 번 있습니다.")])
            assign[int(r["dept_seq"])] = int(r["user_seq"])
        res = self._create(ctx, pjt_seq=pjt_seq, tmpl_seq=h.get("tmpl_seq"), start_date=h.get("start_date"), stage_seqs=stage_seqs, unit_seqs=unit_seqs,
                           dept_assignees=assign, rebuild=h.get("rebuild"), session_id=h.get("session_id"))
        return {"key": {"pjt_seq": pjt_seq}, "message": f"WBS를 만들었습니다. (작업 {res['row_count']}행, 모듈 {res['module_count']}개)"}

    def action_create(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = int((key or {}).get("pjt_seq") or 0)
        assign: dict[int, int] = {}
        for part in str(params.get("dept_assignees") or "").split(","):
            if ":" in part:
                d, u = part.split(":", 1)
                assign[int(d)] = int(u)
        res = self._create(ctx, pjt_seq=pjt_seq, tmpl_seq=params.get("tmpl_seq"), start_date=params.get("start_date"), stage_seqs=_ints(params.get("stage_seqs")),
                           unit_seqs=_ints(params.get("unit_seqs")), dept_assignees=assign, rebuild=params.get("rebuild"), session_id=params.get("session_id"))
        return {"message": f"WBS를 만들었습니다. (작업 {res['row_count']}행, 모듈 {res['module_count']}개)", "result": res, "key": {"pjt_seq": pjt_seq}}

    def action_preview(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = int((key or {}).get("pjt_seq") or 0)
        self._need_pm(ctx, pjt_seq)
        pv = preview_template(ctx.session, pjt_seq=pjt_seq, tmpl_seq=int(params["tmpl_seq"]), stage_seqs=_ints(params.get("stage_seqs")),
                              start_date=params["start_date"], unit_seqs=_ints(params.get("unit_seqs")))
        pv["ship"] = _late(pv["ship"])
        late = [x for x in pv["ship"] if x["late_days"]]
        return {"message": f"만들어질 행 {pv['row_count']}개" + (f", 납품예정일보다 늦은 호기 {len(late)}개" if late else ""), "result": pv}
