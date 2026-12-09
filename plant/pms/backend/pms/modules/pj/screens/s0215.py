"""02-15 템플릿 편집 (설계서 02 5.5절) — 02-14의 행을 열면 나오는 화면. 메뉴 `SET07`(메뉴에 없다). **02-06과 같은 부품**이라 `kind="custom"`, `component="PmsWbsGantt"`이고
머리 `mode`가 `"template"`이다(날짜 대신 상대 일수). 고치는 것은 `SYSADMIN`·`PMO` 권한그룹, `PM`은 읽기만. 편집 잠금은 두지 않는다(템플릿은 작성중 버전 하나를 관리자가 고친다).

저장 처리(번호·계층 검사, 순환 거부)는 `tmpl_edit.py`가 하고 02-06의 `save_tasks`와 같은 방식(편집한 표 전체와 선행관계 전체, 없는 행은 삭제, `ref`는 새 행의 임시 이름)이다.
주소: `/api/v1/pms/pj/02-15/{def|query|save|actions/{id}|excel}`.

## 조회  요청 `{cond: {tmpl_seq(필수)}}` 또는 `{key: {tmpl_seq}}`

| 응답 | 뜻 |
|---|---|
| `head` | `{tmpl_seq, tmpl_name, type_seq, ver, status_cd, status, description, task_count, expand_count, prev_tmpl_seq, mode: "template", can_edit(작성중이고 쓰기 권한), edit_reason, can_new_version(사용·사용중지 템플릿을 고치려면), check_items[{code, level("막음"\\|"경고"), message, tt_seqs}], options{stages, deliv_kinds}}` |
| 시트 `tasks` | 열은 5.5절 표: `disp_id`(ID)·`task_name`·`task_type_cd`·`task_flag_cd`·`stage_seq`(+`stage_name`)·`proc_cd`·`dept_seq`·`plan_days`·`offset_days`·`pred_text`·`is_milestone`·`unit_expand_yn`·`deliv_kind_seq`(+`deliv_kind_name`)·`approver_rule`·`has_guide`. 숨은 열: `tt_seq`(행 키)·`parent_tt_seq`·`depth`·`wbs_no`·`is_leaf`·`expand_effective`(펼침 행이거나 그 하위)·`guide_text`·`guide_file_seq`·`gantt_from`·`gantt_to`(템플릿 시작일을 0일로 둔 간트 막대의 날 수, 펼침 행은 1기) |
| 시트 `deps` | `{pred(선행 tt_seq), succ(후속 tt_seq), dep_type, lag_days, pred_disp_id, succ_disp_id}` |

## 저장 `POST …/save`

요청 `{head: {tmpl_seq, tmpl_name, type_seq, description}, sheets: {tasks: [표 전체], deps: [선행관계 전체]}}`. 행: 있는 행은 `tt_seq`, 새 행은 비우고 `ref`, 상위는 `parent`(tt_seq 또는 ref, STAGE는 null), `task_type_cd`/`task_type`, `task_name`, `task_flag_cd`/`task_flag`,
`stage_seq`, `proc_cd`/`proc`, `dept_seq`, `plan_days`, `offset_days`, `is_milestone`, `unit_expand_yn`, `approver_rule`(PM·PL·부서장), `guide_text`, `deliv_kind_seq`. `deps`를 빼면 선행관계는 그대로 둔다.
막는 것(저장이 거절된다): 계층 규칙·깊이·작업명·STAGE 지정·선행이 말단 아님·순환(422, `cycle_ids`), `작성중`이 아닌 템플릿(409 `template_locked`), 쓰기 권한 없음(403). 그 밖의 점검(1~7)은 저장은 되고 `check_items`로 보인다.
응답 `{key: {tmpl_seq}, message}`.

## 액션

| id | 뜻 |
|---|---|
| `check` 점검 | `{items}`(저장된 템플릿 기준). `사용`으로 바꿀 때는 `막음`이 거절한다(02-14) |
| `edit_new_version` 고치기 | `사용`·`사용중지` 템플릿의 같은 이름 `작성중` 새 버전을 만들고(있으면 그것) `open: {program_id: "02-15", key}`을 준다 |
| `put_guide_file` 가이드 문서 | `tt_seq`·`file_name`·`content_b64` → 04 `file_put`(주인 `가이드 문서`), 그 행의 `guide_file_seq`에 연결(작성중만) |
"""

from __future__ import annotations

import base64
import binascii

from sqlalchemy import select

from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ...sy.access import in_group
from ...sy.services import audit
from ..models import WbStage, WbTemplate, WbTemplateTask
from ..tmpl_edit import check_template, load_template, new_version, save_template
from ..wbsview import deliv_kinds
from plant_common.codes import code

TASK_COLS = [
    F("tt_seq", "행", "int", hidden=True),
    F("parent_tt_seq", "상위 행", "int", hidden=True),
    F("depth", "깊이", "int", hidden=True),
    F("wbs_no", "작업순서", hidden=True),
    F("is_leaf", "말단", "check", readonly=True, hidden=True),
    F("expand_effective", "펼침 대상", "check", readonly=True, hidden=True),
    F("guide_text", "가이드 설명", "textarea", hidden=True),
    F("guide_file_seq", "가이드 문서 키", "int", hidden=True),
    F("gantt_from", "간트 시작(일)", "int", readonly=True, hidden=True),
    F("gantt_to", "간트 끝(일)", "int", readonly=True, hidden=True),
    F("disp_id", "ID", "int", readonly=True, width=50),
    F("task_name", "작업명", width=260),
    F("task_type_cd", "작업유형", "code", major="2004", width=80),
    F("task_flag_cd", "작업종류", "code", major="2005", width=70),
    F("stage_seq", "STAGE", "int", width=60),
    F("stage_name", "STAGE 이름", readonly=True, width=110),
    F("proc_cd", "종류", "code", major="2006", width=70),
    F("dept_seq", "주 담당 부서", "help", help="dept", width=120),
    F("plan_days", "기간", "int", width=60),
    F("offset_days", "시작 오프셋", "int", width=80),
    F("pred_text", "선행작업", readonly=True, width=100),
    F("is_milestone", "마일스톤", "check", width=60),
    F("unit_expand_yn", "호기 펼침", "check", width=70),
    F("deliv_kind_seq", "지정 산출물 종류", "int", width=70),
    F("deliv_kind_name", "지정 산출물 종류 이름", readonly=True, width=130),
    F("approver_rule", "기본 승인자", width=80),
    F("has_guide", "가이드", "check", readonly=True, width=60),
]
DEP_COLS = [F("pred", "선행 행"), F("succ", "후속 행"), F("dep_type", "관계", width=60), F("lag_days", "지연(일)", "int", width=70),
            F("pred_disp_id", "선행 ID", "int", readonly=True), F("succ_disp_id", "후속 ID", "int", readonly=True)]


@screen("02-15")
class TemplateEditScreen(PmsScreen):
    module = "pj"
    menu_cd = "SET07"
    name = "템플릿 편집"
    kind = "custom"
    component = "PmsWbsGantt"
    buttons = ["query", "save"]
    excel_pjt_field = None
    cond = [F("tmpl_seq", "템플릿", "int")]  # 02-14 Jump가 `key`로도 연다(그래서 필수 조건이 아니다)
    head = Head(key=["tmpl_seq"], fields=[
        F("tmpl_seq", "템플릿", "int", hidden=True), F("tmpl_name", "템플릿명", required=True), F("type_seq", "프로젝트유형", "help", help="pj_type", required=True),
        F("ver", "버전", "int", readonly=True), F("status_cd", "상태", "code", major="2011", readonly=True), F("description", "설명", "textarea")])
    sheets = [Sheet(id="tasks", label="템플릿 작업", key=["tt_seq"], columns=TASK_COLS, editable=True, row_add=True, row_delete=True),
              Sheet(id="deps", label="선행관계", key=["pred", "succ"], columns=DEP_COLS, editable=True, row_add=True, row_delete=True)]
    actions = [
        Action(id="check", label="점검", need="read", scope="doc"),
        Action(id="edit_new_version", label="고치기", need="rw", scope="doc", action_cd="group:SYSADMIN,PMO",
               ask="사용 중인 템플릿은 같은 이름의 새 버전(작성중)을 만들어 고칩니다. 계속하시겠습니까?"),
        Action(id="put_guide_file", label="가이드 문서 올리기", need="rw", scope="doc", action_cd="group:SYSADMIN,PMO",
               params=[F("tt_seq", "행", "int", required=True), F("file_name", "파일명", required=True), F("content_b64", "파일 내용(base64)", "textarea", required=True)]),
    ]

    @staticmethod
    def _writer(ctx: ScreenContext) -> bool:
        return in_group(ctx.session, ctx.user.user_seq, "SYSADMIN") or in_group(ctx.session, ctx.user.user_seq, "PMO")

    def _tmpl_seq(self, cond: dict, key: dict | None) -> int:
        v = (key or {}).get("tmpl_seq") or cond.get("tmpl_seq")
        if not v:
            raise Invalid("템플릿을 정해야 합니다.")
        return int(v)

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        tmpl_seq = self._tmpl_seq(cond, key)
        head, rows, deps = load_template(s, tmpl_seq)
        writer = self._writer(ctx)
        draft = head["status_cd"] == code("2011", "작성중", session=s)
        reason = None if (writer and draft) else ("작성중인 템플릿만 고칠 수 있습니다. [고치기]로 새 버전을 만드십시오." if writer else "시스템 관리자와 PMO만 고칠 수 있습니다(읽기 전용).")
        fill_help(s, rows, "dept_seq", "dept")
        head.update({"mode": "template", "can_edit": reason is None, "edit_reason": reason, "can_new_version": writer and not draft,
                     "check_items": check_template(s, tmpl_seq)["items"],
                     "options": {"stages": [{"stage_seq": x.stage_seq, "stage_name": x.stage_name, "gate_code": x.gate_code, "gate_name": x.gate_name}
                                            for x in s.scalars(select(WbStage).where(WbStage.use_yn.is_(True)).order_by(WbStage.stage_order))],
                                 "deliv_kinds": [{"kind_seq": k, "kind_name": n} for k, n in deliv_kinds(s).items()]}})
        return {"head": head, "sheets": {"tasks": {"rows": rows}, "deps": {"rows": deps}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not self._writer(ctx):
            raise Forbidden("템플릿은 시스템 관리자와 PMO만 고칠 수 있습니다. PM은 읽기만 됩니다.")
        h = head or {}
        tmpl_seq = int(h.get("tmpl_seq") or 0)
        rows = [{k: v for k, v in r.items() if k != "_state"} for r in sheets.get("tasks", []) if r.get("_state") != "D"]
        deps = None
        if "deps" in sheets:
            deps = [d for d in sheets["deps"] if d.get("_state") != "D"]
        try:
            res = save_template(s, tmpl_seq=tmpl_seq, head=h, rows=rows, deps=deps, user_seq=ctx.user.user_seq)
        except Invalid as e:  # 요청한 시트 id로 되돌린다(`block`은 이미 tasks·deps)
            raise Invalid(e.message, [FieldError(x.block, x.row, x.field, x.message) for x in e.errors], **e.extra) from None
        audit("시스템설정변경", "wb_template", tmpl_seq, "템플릿 저장", after={"작업 수": res["task_count"]}, session=s)
        warn = [i for i in res["items"]]
        msg = f"저장했습니다. (작업 {res['task_count']}행, 호기 펼침 {res['expand_count']}행)" + (f" 점검 {len(warn)}건이 있습니다." if warn else "")
        return {"key": {"tmpl_seq": tmpl_seq}, "message": msg}

    def action_check(self, ctx: ScreenContext, key, rows, params) -> dict:
        r = check_template(ctx.session, self._tmpl_seq({}, key))
        blocking = [i for i in r["items"] if i["level"] == "막음"]
        return {"message": "점검을 통과했습니다." if not r["items"] else f"점검 결과 막음 {len(blocking)}건, 경고 {len(r['items']) - len(blocking)}건", "result": r}

    def action_edit_new_version(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t, created = new_version(s, tmpl_seq=self._tmpl_seq({}, key), user_seq=ctx.user.user_seq)
        if created:
            audit("시스템설정변경", "wb_template", t.tmpl_seq, f"새 버전: {t.tmpl_name} v{t.ver}", session=s)
        return {"message": f"'{t.tmpl_name}' v{t.ver}(작성중)을 엽니다.", "open": {"program_id": "02-15", "key": {"tmpl_seq": t.tmpl_seq}}}

    def action_put_guide_file(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        tmpl_seq = self._tmpl_seq({}, key)
        tm = s.get(WbTemplate, tmpl_seq)
        if tm is None:
            raise NotFound("템플릿을 찾을 수 없습니다.")
        if tm.status_cd != code("2011", "작성중", session=s):
            raise Conflict("`작성중`인 템플릿만 고칠 수 있습니다.", code="template_locked")
        row = s.get(WbTemplateTask, int(params["tt_seq"]))
        if row is None or row.tmpl_seq != tmpl_seq:
            raise NotFound("이 템플릿의 행이 아닙니다.")
        try:
            data = base64.b64decode(params["content_b64"], validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 내용(base64)이 올바르지 않습니다.") from None
        from pms.modules.gr import services as gr

        r = gr.file_put(s, owner_kind="가이드 문서", owner_key=f"T{row.tt_seq}", file_name=params["file_name"], data=data, pjt_seq=None, user_seq=ctx.user.user_seq)
        row.guide_file_seq = r["file_seq"]
        s.flush()
        return {"message": f"가이드 문서 '{r['file_name']}'를 올렸습니다.", "key": {"tmpl_seq": tmpl_seq}}
