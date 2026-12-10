"""02-07 작업 상세 (설계서 02 5.3절 02-07, 7.12·8.2절) — 작업 하나의 창. 메뉴 `PIN04`·`MYW01`(메뉴에 없다). `kind="입력"`: 머리 + 탭 + 시트.

02-06의 돋보기(Jump `open_detail`), 02-03 `작업정보`(Jump `open_detail`), 03 내 작업의 `작업 상세`(`{program_id: "02-07", key: {task_seq, mode: "mine"}}`)가 연다.

## 조회  요청 `{cond: {task_seq 또는 task_key, mode?}}` 또는 `{key: {task_seq 또는 task_key, mode?}}`

`mode`: `edit`(02-06에서 연 창. 잠금을 쥐고 권한이 있으면 고칠 수 있다) / `my_task`(`mine`도 된다: 03 내 작업에서 연 창. 탭 다섯, 읽기 전용) / `view`(기본. 02-03·06의 화면에서 연 창, 일곱 탭 읽기 전용).

응답 `{head, sheets}`. 모든 열 정의는 `def`에 있다.

| head 키 | 뜻 |
|---|---|
| 작업정보 항목 | 설계서 5.3절 표 그대로: `task_name`·`task_type_cd`·`task_flag_cd`·`proc_cd`·`unit_seq`·`dept_seq`·`plan_from`·`plan_to`·`plan_days`·`is_milestone`·`fc_from`·`fc_to`·`total_float`·`act_from`·`act_to`·`done_rate`·`status_cd`·`prog_status_cd`·`approver_user_seq`(+`approver_text`)·`deliv_kind_seq`(+`deliv_kind_name`)·`memo`·`links_text`(연결) |
| `guide_text`·`guide_file_name`·`guide_file_seq` | 가이드 탭 |
| `pjt_seq`·`task_seq`·`task_key`·`mode`·`pjt_name`·`task_label` | 키와 표시 |
| `visible_tabs` | 그 모드에서 보일 탭 id. 일곱 탭: `info`·`assign`·`preds`·`deliv`·`guide`·`history`·`actual`(실적은 Jump `open_actual`로 03-07을 연다). `my_task`는 `info`·`deliv`·`guide`·`history`·`actual` |
| `can_edit`·`readonly_reason` | 작업정보·자원배정·선행작업의 계획 칸을 고칠 수 있는가(모드 `edit` + 이 프로젝트의 편집 잠금을 내가 쥠 + PM이거나 맡긴 범위 안의 PL + 홀드·종료 아님). 못 하면 사유 |
| `plan_editable` | 기간·계획시작·계획완료를 고칠 수 있는가(말단만. 요약 행은 하위에서 계산) |
| `can_edit_approver` | 승인자는 PM만 고친다(8.2절). 게이트 작업은 `게이트 심사 (PMO)`로 보이고 고칠 수 없다 |
| `can_edit_guide` | 가이드 탭은 PM만 고친다 |
| `is_gate_task`·`is_leaf` | 게이트 작업(04 `gate_of_task`)·말단 |

| 시트 | 열 |
|---|---|
| `assign` 자원배정 | 후보 = 팀 구성의 활성 멤버(역할이 `조회`뿐인 사람 제외) + 지금 배정된 사람. `user_seq`·`user_name`·`dept_name`·`selected`(체크)·`unit_pct`(체크하면 100)·`is_main`(대표, 한 명) |
| `preds` 선행작업 | `pred`(선행 task_key)·`pred_disp_id`·`pred_name`·`dep_type`(1차 `FS` 고정)·`lag_days` |
| `deliv_docs` 산출물 | 그 작업의 04 산출물 글 `doc_seq`·`title`·`kind_name`·`file_cnt`·`eval`·`reg_name`·`reg_at`. (04-18 부품이 생기기 전까지 읽기만. 지정 종류·필수·등록 여부는 head의 `deliv_kind_name`·`deliv_text`) |
| `history` 히스토리 | 그 작업의 `pj_history`: `hist_at`·`kind_cd`(작업/실적 반영)·`item_name`·`before_val`·`after_val`·`by_name` |
| `links` 연결 | 걸린 건수 `{doc("03"\\|"04"\\|"05"), label, count}` — 승인 요청·Over-run·Catch-Up(03), 이슈·리스크·산출물·게이트 점검(04), NCR·검사 결과·자재(05) |

## 저장 `POST …/save`  (창의 `저장` — 한 행으로 `save_tasks`를 부른다)

요청 `{head: {pjt_seq, task_key 또는 task_seq, session_id, …바꾼 항목}, sheets: {assign: [...], preds: [...]}}`. 서버는 지금 저장된 표 전체를 엔진 입력으로 바꾸고 이 작업의 **바뀐 칸만** 덮어 `save_tasks`를 부른다
(편집 잠금이 없으면 409 `lock_required`, 남이 쥐었으면 `lock_lost`, 권한이 없으면 403). 시트를 빼면 그 탭은 건드리지 않는다.
`assign`은 `selected`인 줄만 배정으로 보낸다. `preds`는 이 작업을 후속으로 하는 선행관계 전체다(안 보내면 그대로).
승인자(`approver_user_seq`)는 PM만, 가이드 설명은 PM만 고친다(403). 응답 `{key: {task_seq, task_key}, message}`.

## 액션

| id | params | 뜻 |
|---|---|---|
| `put_guide_file` | `file_name`, `content_b64` | 가이드 문서 올리기(PM만. 04 `file_put`, 주인 `가이드 문서`) |

## Jump

`open_actual`(실적 탭): 03-07 `{key: {task_seq}}`.
`open_deliv`(산출물 탭): 04-18 `{key: {task_seq}}`.
"""

from __future__ import annotations

import base64
import binascii

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from ...sy.models import SyUser
from ..common import children_map, load_tasks, name_of, project_of
from ..edit import save_tasks
from ..history import History
from ..inner import need_project
from ..lock import lock_status
from ..models import PjHistory, WbDep, WbTask, WbTaskAssign
from ..wbsview import my_access, save_rows_from_current, task_rows, team_options

MODES = [{"value": "edit", "label": "편집"}, {"value": "my_task", "label": "내 작업"}, {"value": "view", "label": "보기"}]
ALL_TABS = ["info", "assign", "preds", "deliv", "guide", "history", "actual"]
MY_TASK_TABS = ["info", "deliv", "guide", "history", "actual"]

INFO = [
    F("task_name", "작업명"),
    F("task_type_cd", "작업유형", "code", major="2004"),
    F("task_flag_cd", "작업종류", "code", major="2005"),
    F("proc_cd", "종류", "code", major="2006"),
    F("unit_seq", "호기", "help", help="unit"),
    F("dept_seq", "담당 부서", "help", help="dept"),
    F("plan_from", "시작", "date"),
    F("plan_to", "완료", "date"),
    F("plan_days", "기간", "int"),
    F("is_milestone", "마일스톤", "check"),
    F("fc_from", "예상시작", "date", readonly=True),
    F("fc_to", "예상완료", "date", readonly=True),
    F("total_float", "여유", "int", readonly=True),
    F("act_from", "실적시작", "date", readonly=True),
    F("act_to", "실적완료", "date", readonly=True),
    F("done_rate", "완료율(%)", "rate", readonly=True),
    F("status_cd", "상태", "code", major="3010", readonly=True),
    F("prog_status_cd", "작업상태", "code", major="3020", readonly=True),
    F("approver_user_seq", "승인자", "help", help="user"),
    F("approver_text", "승인자 표시", readonly=True),
    F("deliv_kind_seq", "산출물", "int"),
    F("deliv_kind_name", "산출물 종류", readonly=True),
    F("deliv_text", "산출물 등록", readonly=True),
    F("memo", "메모", "textarea"),
    F("links_text", "연결", "textarea", readonly=True),
]
GUIDE = [F("guide_text", "가이드 설명", "textarea"), F("guide_file_name", "가이드 문서", readonly=True), F("guide_file_seq", "가이드 문서 키", "int", hidden=True)]
IDS = [F("pjt_seq", "프로젝트", "int", hidden=True), F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True),
       F("session_id", "편집 창 식별자", hidden=True), F("mode", "열기 방식", "select", options=MODES, hidden=True)]

ASSIGN_COLS = [F("user_seq", "사용자", "int", hidden=True), F("selected", "선택", "check", width=50), F("user_name", "이름", readonly=True, width=100),
               F("dept_name", "부서", readonly=True, width=120), F("unit_pct", "단위(%)", "int", width=70), F("is_main", "대표", "check", width=50)]
PRED_COLS = [F("pred", "선행 작업 키", hidden=True), F("pred_disp_id", "ID", "int", width=60), F("pred_name", "작업", readonly=True, width=240),
             F("dep_type", "관계", width=60), F("lag_days", "지연(일)", "int", width=70)]
DOC_COLS = [F("doc_seq", "산출물", "int", hidden=True), F("kind_name", "산출물 분류", readonly=True, width=130), F("title", "산출물", readonly=True, width=220),
            F("file_cnt", "파일 수", "int", readonly=True, width=60), F("eval", "평가", readonly=True, width=70),
            F("reg_name", "등록자", readonly=True, width=90), F("reg_at", "등록일", "datetime", readonly=True, width=140)]
HIST_COLS = [F("hist_seq", "기록", "int", hidden=True), F("hist_at", "일시", "datetime", readonly=True, width=140), F("kind_cd", "구분", "code", major="2010", readonly=True, width=80),
             F("item_name", "항목", readonly=True, width=120), F("before_val", "변경 전", readonly=True, width=180), F("after_val", "변경 후", readonly=True, width=180),
             F("by_name", "처리자", readonly=True, width=90)]
LINK_COLS = [F("doc", "문서", readonly=True, width=50), F("label", "연결", readonly=True, width=160), F("count", "건수", "int", readonly=True, width=60)]


@screen("02-07")
class TaskDetailScreen(PmsScreen):
    module = "pj"
    menu_cd = ("PIN04", "MYW01")
    name = "작업 상세"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True), F("mode", "열기 방식", "select", options=MODES)]
    head = Head(key=["task_seq"], fields=IDS + INFO + GUIDE)
    tabs = [Tab(id="info", label="작업정보", blocks=["links"], head_fields=[f.name for f in INFO]),
            Tab(id="assign", label="자원배정", blocks=["assign"]),
            Tab(id="preds", label="선행작업", blocks=["preds"]),
            Tab(id="deliv", label="산출물", blocks=["deliv_docs"]),
            Tab(id="guide", label="가이드", blocks=[], head_fields=["guide_text", "guide_file_name"]),
            Tab(id="history", label="히스토리", blocks=["history"]),
            Tab(id="actual", label="실적", blocks=[])]
    sheets = [
        Sheet(id="links", label="연결", key=["label"], columns=LINK_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="assign", label="자원배정", key=["user_seq"], columns=ASSIGN_COLS, editable=True, row_add=False, row_delete=False),
        Sheet(id="preds", label="선행작업", key=["pred"], columns=PRED_COLS, editable=True, row_add=True, row_delete=True),
        Sheet(id="deliv_docs", label="산출물", key=["doc_seq"], columns=DOC_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="history", label="히스토리", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
    ]
    jumps = [Jump(id="open_actual", label="실적", target="03-07", from_="head"),
             Jump(id="open_deliv", label="산출물", target="04-18", from_="head")]
    actions = [Action(id="put_guide_file", label="가이드 문서 올리기", need="rw", scope="doc",
                      params=[F("file_name", "파일명", required=True), F("content_b64", "파일 내용(base64)", "textarea", required=True)])]

    # ---------------------------------------------------------------- 도우미
    def _task(self, s: Session, cond: dict, key: dict | None) -> WbTask:
        k = key or {}
        t = None
        if k.get("task_seq") or cond.get("task_seq"):
            t = s.get(WbTask, int(k.get("task_seq") or cond.get("task_seq")))
        elif k.get("task_key") or cond.get("task_key"):
            t = s.scalars(select(WbTask).where(WbTask.task_key == (k.get("task_key") or cond.get("task_key")))).first()
        else:
            raise Invalid("작업을 정해야 합니다(task_seq 또는 task_key).")
        if t is None:
            raise NotFound("작업을 찾을 수 없습니다.")
        return t

    @staticmethod
    def _mode(cond: dict, key: dict | None) -> str:
        m = (key or {}).get("mode") or cond.get("mode") or "view"
        return "my_task" if m in ("mine", "my_task") else ("edit" if m == "edit" else "view")

    def _links(self, s: Session, t: WbTask) -> list[dict]:
        out: list[dict] = []
        try:
            from pms.modules.wk import services as wk

            v = (wk.wk_count_refs(s, task_seqs=[t.task_seq]) or {}).get(t.task_seq) or {}
            out += [{"doc": "03", "label": lb, "count": v.get(k, 0)} for k, lb in (("req_cnt", "승인 요청"), ("overrun_cnt", "Over-run"), ("catchup_cnt", "Catch-Up Plan"))]
        except ImportError:
            pass
        try:
            from pms.modules.gr import services as gr

            v = (gr.ref_count_by_task(s, task_seqs=[t.task_seq]) or {}).get(t.task_seq) or {}
            out += [{"doc": "04", "label": lb, "count": v.get(k, 0)} for k, lb in (("issue_count", "이슈"), ("risk_count", "리스크"), ("doc_count", "산출물"),
                                                                              ("check_count", "게이트 점검 항목"))]
        except ImportError:
            pass
        try:
            from pms.modules.mf import services as mf

            v = (mf.count_refs(s, task_keys=[t.task_key]) or {}).get(t.task_key) or {}
            out += [{"doc": "05", "label": lb, "count": v.get(k, 0)} for k, lb in (("ncr_cnt", "NCR"), ("insp_cnt", "검사 결과"), ("mat_link_cnt", "자재"))]
        except ImportError:
            pass
        return out

    def _docs(self, s: Session, t: WbTask) -> list[dict]:
        try:
            from pms.modules.gr.models import DvDoc, DvKind
        except ImportError:
            return []
        kinds = {k.kind_seq: k.kind_name for k in s.scalars(select(DvKind))}
        docs = list(s.scalars(select(DvDoc).where(DvDoc.task_seq == t.task_seq, DvDoc.is_deleted.is_(False)).order_by(DvDoc.doc_seq)))
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({d.created_by for d in docs if d.created_by} or {0})))}
        return [{"doc_seq": d.doc_seq, "kind_name": kinds.get(d.kind_seq), "title": d.title, "file_cnt": d.file_cnt, "eval": code_name(d.eval_cd, session=s) if d.eval_cd else None,
                 "reg_name": names.get(d.created_by), "reg_at": d.created_at} for d in docs]

    def _guide_file(self, s: Session, t: WbTask) -> str | None:
        if not t.guide_file_seq:
            return None
        try:
            from pms.modules.gr.models import DvFile

            f = s.get(DvFile, t.guide_file_seq)
            return f.file_name if f is not None and not f.is_deleted else None
        except ImportError:
            return None

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        t = self._task(s, cond, key)
        need_project(ctx, t.pjt_seq, "PJ_VIEW", partner_ok=True)
        p = project_of(s, t.pjt_seq)
        mode = self._mode(cond, key)
        tasks = load_tasks(s, t.pjt_seq)
        access = my_access(s, p, ctx.user.user_seq, tasks)
        rows = task_rows(s, p, user_seq=ctx.user.user_seq, access=access)
        row = next(r for r in rows if r["task_seq"] == t.task_seq)
        ch = children_map(tasks)
        is_leaf = not ch.get(t.task_seq)
        lk = lock_status(s, pjt_seq=t.pjt_seq)
        mine = lk is not None and lk["user_seq"] == ctx.user.user_seq
        reason = None
        if mode != "edit":
            reason = "이 창은 읽기 전용입니다. 02-06에서 [편집] 뒤에 여십시오." if mode == "view" else "내 작업에서 연 창은 읽기 전용입니다."
        elif access["closed"]:
            reason = "홀드·종료된 프로젝트는 편집할 수 없습니다."
        elif t.parent_seq is None:
            reason = "PROJECT 행은 고칠 수 없습니다."
        elif not (access["is_pm"] or access["is_pl"]):
            reason = "PM과 맡긴 범위가 있는 PL만 고칠 수 있습니다."
        elif not mine:
            reason = "편집 잠금을 쥔 사람만 고칠 수 있습니다." if lk is None else f"{lk['user_name']}님이 편집 중입니다."
        elif not row["in_scope"]:
            reason = "맡긴 범위 밖의 작업입니다."
        can_edit = reason is None
        is_gate = bool(row["is_gate_task"])
        head = {**row, "pjt_seq": t.pjt_seq, "task_seq": t.task_seq, "task_key": t.task_key, "mode": mode, "pjt_name": p.pjt_name,
                "task_label": f"{row['disp_id']} {row['task_name'] or ''}".strip(), "is_leaf": is_leaf,
                "guide_text": t.guide_text, "guide_file_seq": t.guide_file_seq, "guide_file_name": self._guide_file(s, t),
                "links_text": None, "visible_tabs": MY_TASK_TABS if mode == "my_task" else ALL_TABS, "can_edit": can_edit,
                "readonly_reason": reason, "plan_editable": can_edit and row["is_work_leaf"],
                "can_edit_approver": can_edit and access["is_pm"] and not is_gate and row["is_work_leaf"],
                "can_edit_guide": can_edit and access["is_pm"]}
        links = self._links(s, t)
        head["links_text"] = " · ".join(f"{x['label']} {x['count']}" for x in links) + " 건" if links else None
        out: dict = {"head": head, "sheets": {"links": {"rows": links}, "deliv_docs": {"rows": self._docs(s, t)},
                                              "history": {"rows": self._history(s, t)}}}
        if mode != "my_task":
            out["sheets"]["assign"] = {"rows": self._assign(s, t)}
            out["sheets"]["preds"] = {"rows": self._preds(s, t, tasks)}
        return out

    def _history(self, s: Session, t: WbTask) -> list[dict]:
        found = list(s.scalars(select(PjHistory).where(PjHistory.pjt_seq == t.pjt_seq, PjHistory.task_key == t.task_key)
                               .order_by(PjHistory.hist_at.desc(), PjHistory.hist_seq.desc()).limit(500)))
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({h.by_user_seq for h in found} or {0})))}
        return [{"hist_seq": h.hist_seq, "hist_at": h.hist_at, "kind_cd": h.kind_cd, "item_name": h.item_name, "before_val": h.before_val,
                 "after_val": h.after_val, "by_name": names.get(h.by_user_seq)} for h in found]

    def _assign(self, s: Session, t: WbTask) -> list[dict]:
        cur = {a.user_seq: a for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t.task_seq))}
        team = team_options(s, t.pjt_seq)
        seen = set()
        out = []
        for m in team:
            if not m["can_assign"] and m["user_seq"] not in cur:
                continue
            a = cur.get(m["user_seq"])
            seen.add(m["user_seq"])
            out.append({"user_seq": m["user_seq"], "selected": a is not None, "user_name": m["user_name"], "dept_name": m["dept_name"],
                        "unit_pct": a.unit_pct if a else 100, "is_main": bool(a.is_main) if a else False})
        for uid, a in cur.items():  # 팀에서 빠진 사람이 아직 배정되어 있으면 그대로 보인다
            if uid not in seen:
                u = s.get(SyUser, uid)
                out.append({"user_seq": uid, "selected": True, "user_name": u.user_name if u else None, "dept_name": None, "unit_pct": a.unit_pct,
                            "is_main": bool(a.is_main)})
        return out

    def _preds(self, s: Session, t: WbTask, tasks: list[WbTask]) -> list[dict]:
        by_seq = {x.task_seq: x for x in tasks}
        out = []
        for d in s.scalars(select(WbDep).where(WbDep.pjt_seq == t.pjt_seq, WbDep.succ_task_seq == t.task_seq)):
            a = by_seq.get(d.pred_task_seq)
            if a is not None:
                out.append({"pred": a.task_key, "pred_disp_id": a.disp_id, "pred_name": a.task_name, "dep_type": name_of(s, d.dep_type_cd), "lag_days": d.lag_days or 0})
        out.sort(key=lambda r: r["pred_disp_id"] or 0)
        return out

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        t = self._task(s, {}, {"task_seq": h.get("task_seq"), "task_key": h.get("task_key")})
        self.require_project(ctx, t.pjt_seq, "WB_EDIT")
        p = project_of(s, t.pjt_seq)
        access = my_access(s, p, ctx.user.user_seq)
        changes: dict = {}
        cur_vals = {"task_name": t.task_name, "task_type_cd": t.task_type_cd, "task_flag_cd": t.task_flag_cd, "proc_cd": t.proc_cd, "unit_seq": t.unit_seq,
                    "dept_seq": t.dept_seq, "plan_from": t.plan_from, "plan_to": t.plan_to, "plan_days": t.plan_days, "is_milestone": bool(t.is_milestone),
                    "approver_user_seq": t.approver_user_seq, "deliv_kind_seq": t.deliv_kind_seq, "memo": t.memo, "guide_text": t.guide_text}
        for k, cur in cur_vals.items():
            if k not in h:
                continue
            new = h[k]
            if isinstance(new, str) and new == "" and k not in ("task_name",):
                new = None
            if new != cur:
                changes[k] = new
        if "task_name" in changes and name_of(s, t.task_type_cd) == "STAGE":
            changes.pop("task_name")  # STAGE 행의 이름은 표준 STAGE 이름이다
        if "plan_days" in changes and "plan_to" in changes and "plan_from" not in changes:
            changes.pop("plan_days")  # 완료를 직접 고쳤으면 기간은 서버가 다시 센다
        elif "plan_days" in changes and "plan_to" in changes:
            changes.pop("plan_to")  # 시작과 기간을 같이 고쳤으면 완료는 서버가 다시 센다
        if "guide_text" in changes and not access["is_pm"]:
            raise Forbidden("가이드 탭은 프로젝트 PM만 고칠 수 있습니다.")
        if "approver_user_seq" in changes and not access["is_pm"]:
            raise Forbidden("승인자는 프로젝트 PM만 고칠 수 있습니다.")
        if "assign" in sheets:
            changes["assignees"] = [{"user_seq": int(r["user_seq"]), "unit_pct": int(r.get("unit_pct") or 100), "is_main": bool(r.get("is_main"))}
                                    for r in sheets["assign"] if r.get("selected") and r.get("_state") != "D"]
        dep_changes = None
        if "preds" in sheets:
            items = [{"pred": r.get("pred") or r.get("pred_key"), "dep_type": r.get("dep_type") or "FS", "lag_days": r.get("lag_days") or 0}
                     for r in sheets["preds"] if r.get("_state") != "D" and (r.get("pred") or r.get("pred_key"))]
            dep_changes = {t.task_key: items}
        rows, deps = save_rows_from_current(s, t.pjt_seq, changes={t.task_key: changes}, dep_changes=dep_changes)
        try:
            res = save_tasks(s, pjt_seq=t.pjt_seq, rows=rows, deps=deps, user_seq=ctx.user.user_seq, session_id=h.get("session_id") or None)
        except Invalid as e:  # 한 행의 오류를 이 창의 칸으로 되돌린다
            errs = [FieldError("head" if x.block == "rows" else ("preds" if x.block == "deps" else x.block), None if x.block == "rows" else x.row, x.field, x.message)
                    for x in e.errors]
            raise Invalid(e.message, errs, **e.extra) from None
        msg = "저장했습니다." + (f" 경고 {len(res['warnings'])}건이 있습니다." if res.get("warnings") else "")
        return {"key": {"task_seq": t.task_seq, "task_key": t.task_key}, "message": msg}

    # ---------------------------------------------------------------- 가이드 문서·Jump
    def action_put_guide_file(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t = self._task(s, {}, key)
        self.require_project(ctx, t.pjt_seq, "WB_EDIT")
        if not my_access(s, project_of(s, t.pjt_seq), ctx.user.user_seq)["is_pm"]:
            raise Forbidden("가이드 문서는 프로젝트 PM만 올릴 수 있습니다.")
        try:
            data = base64.b64decode(params["content_b64"], validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 내용(base64)이 올바르지 않습니다.") from None
        from pms.modules.gr import services as gr

        r = gr.file_put(s, owner_kind="가이드 문서", owner_key=t.task_key, file_name=params["file_name"], data=data, pjt_seq=t.pjt_seq,
                        user_seq=ctx.user.user_seq)
        old = t.guide_file_seq
        t.guide_file_seq = r["file_seq"]
        s.flush()
        History(s, t.pjt_seq, ctx.user.user_seq, "화면").add("작업", "가이드 문서", before=old, after=r["file_name"], task=t)
        return {"message": f"가이드 문서 '{r['file_name']}'를 올렸습니다.", "key": {"task_seq": t.task_seq}}

    def jump_open_actual(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업을 정해야 합니다.")
        t = self._task(ctx.session, {}, {"task_seq": rows[0]["task_seq"]})
        need_project(ctx, t.pjt_seq, "PJ_VIEW", partner_ok=True)
        return {"program_id": "03-07", "key": {"task_seq": t.task_seq}}

    def jump_open_deliv(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """`산출물` 탭: 04의 작업 산출물 탭(04-18)을 `{key: {task_seq}}`로 연다(04 5.17절)."""
        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업을 정해야 합니다.")
        t = self._task(ctx.session, {}, {"task_seq": rows[0]["task_seq"]})
        need_project(ctx, t.pjt_seq, "PJ_VIEW", partner_ok=True)
        return {"program_id": "04-18", "key": {"task_seq": t.task_seq}}
