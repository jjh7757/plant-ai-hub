"""02-06 작업 (WBS·간트) (설계서 02 5.3절, 7.1~7.5·7.12·7.13·8.2절) — 프로젝트 안 화면. 메뉴 `PIN04`(협력업체도 연다: 보기만).

편집 표 + 간트는 공용 틀로 못 그린다 → `kind="custom"`, `component="PmsWbsGantt"`. 화면 앱의 컴포넌트가 이 파일이 주는 자료를 그린다.
**계산은 엔진(`wbs.py`·`edit.py`·`lock.py` …)이 한다. 이 화면은 엔진의 처리를 부르는 얇은 층이다.**
주소는 다른 화면과 같다: `/api/v1/pms/pj/02-06/{def|query|save|actions/{id}|jump/{id}|excel}`.

## 조회 `POST …/query`  요청 `{cond: {pjt_seq(필수), view_cd?, dept_seq?, assignee_user_seq?, task_type_cd?, status_cd?, unit_seq?}}`

필터 조건은 행을 빼지 않는다(편집 표는 전체가 있어야 저장할 수 있다). 대신 행마다 `hit`(맞으면 true, 그 행의 상위 행도 true)를 준다. 조건이 없으면 모두 true.
`view_cd`는 코드 2016(`전체`·`내 작업`·`지연 작업`·`크리티컬`·`주요·Key`·`마일스톤`). `내 작업`은 로그인한 사람의 배정 기준이다.

응답 `{head: {...}, sheets: {tasks: {rows}, deps: {rows}}}`.

### head 키

| 키 | 뜻 |
|---|---|
| `pjt_seq`·`pjt_no`·`pjt_name`·`status_cd`·`status`·`mgmt_status` | 프로젝트 요약. 상태는 판정 상태(2001) 이름, `mgmt_status`는 관리 상태 이름(진행·홀드·종료) |
| `is_closed`·`edit_blocked_reason` | 홀드·종료면 true와 문구(`[편집]`이 흐리다) |
| `auto_schedule_yn`·`today`·`me`·`tmpl_seq`·`tmpl_ver`·`plan_from`·`plan_to`·`fc_to`·`task_count` | 자동일정(true면 날짜·선행을 고칠 때 후속을 민다), 오늘, 로그인한 `user_seq`, 만든 템플릿, PROJECT 행 계획·예상, 작업 수(PROJECT 제외) |
| `role` | `{is_pm, is_pl, roles, can_edit(PM이거나 맡긴 범위가 있는 PL, 홀드·종료면 거짓), scope_task_seqs(null=전체, 목록=PL의 맡긴 범위), can_edit_approver(PM만), can_stage_edit(STAGE 추가·삭제·예상일정 반영은 PM만), can_baseline, can_template, can_force_unlock, can_set_auto_schedule}` |
| `lock` | `{state: "free"\\|"mine"\\|"other", user_seq, user_name, started_at, last_active_at, session_id}`. `state`는 로그인한 사람 기준이다 |
| `banner` | 표 위 글: `프로젝트 편집 시작시간 : (일시) (이름)` / `(이름)님이 (일시)부터 편집 중입니다` / `읽기 전용 — 편집하려면 [편집]` |
| `catchup` | Catch-Up Plan에서 연 편집이면 `{catchup_seq, text}`(`… 반영 중 — 저장한 뒤 [변경계획]으로 기준선을 남기세요`), 아니면 null |
| `empty_wbs`·`can_make_from_template`·`can_rebuild` | PROJECT 행뿐이면 가운데에 [템플릿에서 만들기]·[빈 WBS로 시작]. `can_rebuild`는 WBS가 있어도 기준선·실적이 없을 때의 [다시 만들기] |
| `baselines`·`has_initial`·`current_baseline`·`reasons` | 기준선 목록(`list_baselines`의 줄), 초기계획 유무, 가장 최근 기준선 번호, 변경 사유 목록 |
| `open_counts` | 03 `wk_open_counts`: `pending_req_cnt`(진행중 승인 요청)·`open_overrun_cnt`·`effective_overrun_cnt`·`active_catchup_cnt` — 표 위 표시 |
| `warnings` | 지금 계획에 대한 7.9절 경고(`{code, message, count, task_keys}`: `NO_ASSIGNEE`·`KEY_NOT_LAST`·`NO_SHIP`·`SHIP_LATE`·`DELIV_UNSET`)와 막는 것(`blocking`) — 저장 뒤 띠 |
| `blocking` | 기준선 저장을 막는 것(`DATE_BLANK`·`CYCLE`·`PROJECT_CLOSED`) |
| `gate_markers` | 간트 `GR①…` 표식: `[{gate_code, gate_name, status_name, task_key(게이트 작업 행), plan_to}]` |
| `due_markers` | 간트 `납기 MM-DD` 표식: `[{unit_seq, erp_unit_no, due_date}]` |
| `options` | 콤보 자료: `stages`(표준 STAGE), `units`(05 호기), `team`(활성 멤버 `{user_seq, user_name, dept_name, roles, can_assign, can_approve}`), `deliv_kinds`(04 산출물 종류) |

### 시트 `tasks` (행 = 표의 한 줄. 깊이 우선 순서, 첫 줄이 PROJECT 행)

열 이름 = 6.4절 컬럼 이름. 열 정의는 `def`의 시트 `tasks`(설계서 5.3절 표의 열 순서·이름)다. 편집할 수 있는 열: 작업명·작업유형·작업종류·기간·계획시작·계획완료·종류(`proc_cd`)·호기(`unit_seq`)·담당 부서(`dept_seq`)·
승인자(`approver_user_seq`)·마일스톤·메모·가이드 설명·지정 산출물 종류(`deliv_kind_seq`)·담당자(`assignees`)·선행작업(`deps` 시트). 나머지는 회색(읽기 전용)이다.
`pred_text`·`assignee_text`·`status`·`task_type`·`task_flag`·`proc`·`dept_nm`·`approver_user_nm`·`unit_nm`은 보여 주는 글이다.

| 덧붙은 칸 | 뜻 |
|---|---|
| `module_text` | 모듈 행의 `n/m`(05 `module_counts`) |
| `gate_text`·`gate_status`·`is_gate_task` | STAGE 행의 게이트(`GR1 착수 검토`, 04 `gate_of_task`), 게이트 작업(Key) 여부 |
| `deliv_text`·`deliv_kind_name`·`deliv_required`·`deliv_registered` | 산출물 열(`열정산서 O`/`미지정 X`, 04 `deliv_required_check`) |
| `approver_text` | 승인자 열: 비우면 `=== PM ===`, 게이트 작업은 `게이트 심사 (PMO)`(고칠 수 없다) |
| `in_scope` | 이 사람이 (잠금을 쥐면) 고칠 수 있는 행: PM은 PROJECT 아닌 모든 행, PL은 맡긴 범위의 행과 그 하위. 범위 밖 행은 회색 |
| `hit` | 필터에 맞는 행 |
| `assignees` | `[{user_seq, user_name, unit_pct, is_main}]` |
| `preds` | 이 행의 선행 `[{pred_task_seq, pred_key, pred_disp_id, dep_type, lag_days}]`(편집은 `deps` 시트로) |

### 시트 `deps` (행 = 선행관계 하나)

`{pred(선행 task_key), succ(후속 task_key), dep_type("FS"), lag_days, pred_disp_id, succ_disp_id}`. 선행작업 칸의 `5+3`은 화면 앱이 ID → `task_key`로 바꿔 이 모양으로 보낸다.

## 저장 `POST …/save`  (편집 잠금을 쥔 사람만)

요청 `{head: {pjt_seq, session_id}, sheets: {tasks: [...편집한 표 전체(PROJECT 행 뺀 모든 행, 위에서 아래 순서)], deps: [...선행관계 전체]}}`.
행은 `save_tasks`(`edit.py` 머리 주석) 입력 그대로다: 있는 행은 `task_key`, 새 행은 비우고 `ref`(임시 이름), 상위는 `parent`(task_key 또는 ref, STAGE는 null),
`task_type_cd`(코드) 또는 `task_type`(이름), `task_flag_cd`/`task_flag`, `proc_cd`/`proc`, `task_name`, `plan_from`·`plan_to`·`plan_days`, `unit_seq`, `dept_seq`, `is_milestone`,
`approver_user_seq`, `deliv_kind_seq`, `memo`, `guide_text`, `stage_seq`(STAGE 행), `assignees`. 없는 행은 삭제로 본다(삭제 점검은 서버가 다시 센다).
`sheets.deps`를 빼면 선행관계는 그대로 둔다. `_state`는 쓰지 않는다(`D`로 표시한 행은 없는 행으로 본다). PROJECT 행이 섞여 오면 서버가 뺀다.
오류: 422 `errors[]`의 `block`은 `tasks`·`deps`, `row`는 요청한 순서(0부터). 순환이면 `cycle_ids`. 409 `lock_required`(잠금 없음)·`lock_lost`(남의 것)·`delete_blocked`(`blocked`)·`project_closed`. 403: PM도 맡긴 범위가 있는 PL도 아님,
PL이 범위 밖·STAGE·승인자를 고침. 응답 `{key: {pjt_seq}, message}`.
저장 결과 전체(`added`·`updated`·`deleted`·`id_map`·`warnings`·`schedule`…)가 필요하면 액션 `save_wbs`를 쓴다.

## 액션 `POST …/actions/{id}`  요청 `{key: {pjt_seq}, rows?, params?}` → `{message, result?}`

| id (버튼) | params | 응답 `result` | 오류 |
|---|---|---|---|
| `lock_acquire` (편집) | `session_id`(창마다 새로 만든 글), `take_over`(다른 창의 편집 가져오기) | `{ok, session_id, started_at, took_over, lock}` | 409 `locked`(`locked_name`·`locked_since`), 409 `other_window`(같은 사람의 다른 창이 쥠 → `take_over`로 다시), 409 `project_closed`, 403 |
| `lock_heartbeat` (1분마다) | `session_id` | `{ok, error(expired\\|lost)}` | — |
| `lock_release` (종료) | `session_id`, `discard`(저장하지 않고 끝냄 → Catch-Up 연결도 비운다) | `{released}` | — |
| `lock_force` (잠금 해제) | — | `{released, holder}` | 403(PM·`SYSADMIN` 아님) |
| `save_wbs` (저장) | `session_id`, `deps`(선행관계 전체 목록, 안 주면 건드리지 않음), `rows`(표 전체) | `save_tasks` 출력 그대로 | `save`와 같다 |
| `check_delete` (삭제) | rows = 지울 행(하위는 서버가 더한다) | `{ok, target_count, blocked[{task_key, text, reasons[]}], warnings}` | 403 |
| `set_auto_schedule` (자동일정 켜기·끄기) | `on` | `{auto_schedule_yn}` | 403(PM만), 409(다른 사람이 편집 중) |
| `forecast_to_plan` (예상일정 반영) | rows = 고른 행(없으면 전체) | `{rows: [{task_key, disp_id, plan_from, plan_to}], count}` — 화면이 노란 칸으로 넣는다(저장은 [저장]) | 403(PM만), 409 `lock_required` |
| `cancel_catchup` (계획 변경안 취소) | — | `{cancelled}` | 409(걸린 Catch-Up 없음) |

## Jump `POST …/jump/{id}`  (고른 행 `rows`, `from`이 head면 `[{pjt_seq}]`)

| id | 대상 |
|---|---|
| `open_detail` (돋보기) | 02-07 `{key: {task_seq, task_key, mode: "edit"\\|"view"}}` |
| `to_template` | 02-08 `{cond: {pjt_seq}}` (PM만) |
| `to_baseline_init`·`to_baseline_change` | 02-09 `{cond: {pjt_seq, kind: "초기"\\|"변경"}}` (PM만) |
| `to_compare` | 02-10 `{cond: {pjt_seq}}` |

엑셀 다운로드는 틀의 `GET …/excel`(시트 `tasks`·`deps`의 보이는 열). 간트 눈금·레벨별·필드보기·크리티컬 패스 표시·Table/Gantt View는 화면 앱의 몫이다(`필드보기`의 사용자별 기억은 서버 테이블이 없어 브라우저에 둔다).
엑셀 업로드·SS/FF/SF·모듈 일괄 생성은 2차다.
"""

from __future__ import annotations

from plant_common.errors import Conflict, FieldError, Forbidden, Invalid
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..baseline import check_baseline
from ..common import load_tasks, project_of
from ..edit import check_delete, save_tasks
from ..history import History
from ..inner import PJT_COND, need_project
from ..lock import acquire_lock, force_release, heartbeat, lock_status, release_lock
from ..draft import cancel_plan_draft
from ..wbsview import dep_rows, my_access, project_head, task_rows

TASK_COLS = [
    F("task_seq", "작업", "int", hidden=True),
    F("task_key", "작업 키", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("parent_key", "상위 작업 키", hidden=True),
    F("depth", "깊이", "int", hidden=True),
    F("is_leaf", "말단", "check", readonly=True, hidden=True),
    F("is_work_leaf", "말단 작업", "check", readonly=True, hidden=True),
    F("is_gate_task", "게이트 작업", "check", readonly=True, hidden=True),
    F("in_scope", "편집 범위", "check", readonly=True, hidden=True),
    F("hit", "필터 적중", "check", readonly=True, hidden=True),
    F("is_critical", "크리티컬", "check", readonly=True, hidden=True),
    F("stage_seq", "STAGE", "int", hidden=True),
    F("deliv_kind_seq", "지정 산출물 종류", "int", hidden=True),
    F("memo", "메모", "textarea", hidden=True),
    F("guide_text", "가이드 설명", "textarea", hidden=True),
    F("expand_group_key", "호기 펼침 묶음", hidden=True),
    # ---- 5.3절 표의 열 (순서 그대로)
    F("disp_id", "ID", "int", readonly=True, width=50),
    F("wbs_no", "작업순서", readonly=True, width=80),
    F("task_name", "작업명", width=260),
    F("module_text", "모듈 완료", readonly=True, width=70),
    F("task_type_cd", "작업유형", "code", major="2004", width=80),
    F("task_flag_cd", "작업종류", "code", major="2005", width=70),
    F("status_cd", "상태", "code", major="3010", readonly=True, width=70),
    F("prog_status_cd", "작업상태", "code", major="3020", readonly=True, width=80),
    F("plan_days", "기간", "int", width=60),
    F("plan_from", "계획시작", "date", width=100),
    F("plan_to", "계획완료", "date", width=100),
    F("act_from", "실적시작", "date", readonly=True, width=100),
    F("act_to", "실적완료", "date", readonly=True, width=100),
    F("done_rate", "완료율", "rate", readonly=True, width=70),
    F("pred_text", "선행작업", width=100),
    F("assignee_text", "담당자", width=180),
    F("fc_from", "예상시작", "date", readonly=True, width=100),
    F("fc_to", "예상완료", "date", readonly=True, width=100),
    F("total_float", "여유", "int", readonly=True, width=60),
    F("plan_mh", "계획공수", "qty", readonly=True, width=70),
    F("proc_cd", "종류", "code", major="2006", width=70),
    F("unit_seq", "호기", "help", help="unit", width=80),
    F("dept_seq", "담당 부서", "help", help="dept", width=110),
    F("approver_user_seq", "승인자", "help", help="user", width=100),
    F("approver_text", "승인자 표시", readonly=True, hidden=True),
    F("deliv_text", "산출물", readonly=True, width=140),
    F("gate_text", "게이트", readonly=True, width=140),
    F("is_milestone", "마일스톤", "check", width=60),
]
DEP_COLS = [
    F("pred", "선행 작업 키"), F("succ", "후속 작업 키"), F("dep_type", "관계", width=60), F("lag_days", "지연(일)", "int", width=70),
    F("pred_disp_id", "선행 ID", "int", readonly=True), F("succ_disp_id", "후속 ID", "int", readonly=True),
]
SESSION = F("session_id", "편집 창 식별자", hidden=True)


def _pjt_of(key, rows, params) -> int:
    for src in (key or {}, params or {}, (rows or [{}])[0] if rows else {}):
        if src.get("pjt_seq"):
            return int(src["pjt_seq"])
    raise Invalid("프로젝트를 정해야 합니다.")


def _iso(v):
    return v.isoformat(timespec="seconds") if v is not None else None


@screen("02-06")
class WbsGanttScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN04"
    in_menu = True
    name = "작업"
    kind = "custom"
    component = "PmsWbsGantt"
    buttons = ["query", "save"]
    cond = [PJT_COND, F("view_cd", "보기 필터", "code", major="2016"), F("dept_seq", "부서", "help", help="dept"),
            F("assignee_user_seq", "담당자", "help", help="user"), F("task_type_cd", "유형", "code", major="2004"),
            F("status_cd", "상태", "code", major="3010"), F("unit_seq", "호기", "int")]
    head = Head(key=["pjt_seq"], fields=[F("pjt_seq", "프로젝트", "int", hidden=True), SESSION])
    sheets = [Sheet(id="tasks", label="작업", key=["task_key"], columns=TASK_COLS, editable=True, row_add=True, row_delete=True),
              Sheet(id="deps", label="선행관계", key=["pred", "succ"], columns=DEP_COLS, editable=True, row_add=True, row_delete=True)]
    jumps = [Jump(id="open_detail", label="작업 상세", target="02-07", from_="tasks"),
             Jump(id="to_template", label="템플릿에서 만들기", target="02-08", from_="head"),
             Jump(id="to_baseline_init", label="초기계획", target="02-09", from_="head"),
             Jump(id="to_baseline_change", label="변경계획", target="02-09", from_="head"),
             Jump(id="to_compare", label="계획비교", target="02-10", from_="head")]
    actions = [
        Action(id="lock_acquire", label="편집", need="rw", scope="doc",
               params=[SESSION, F("take_over", "다른 창의 편집 가져오기", "check")]),
        Action(id="lock_heartbeat", label="편집 신호", need="rw", scope="doc", params=[SESSION]),
        Action(id="lock_release", label="종료", need="rw", scope="doc", params=[SESSION, F("discard", "저장하지 않고 끝냄", "check")]),
        Action(id="lock_force", label="잠금 해제", need="rw", scope="doc", ask="다른 사람의 편집을 풀면 그 사람의 저장하지 않은 바뀐 내용이 버려집니다. 계속하시겠습니까?"),
        Action(id="save_wbs", label="저장(결과 전체)", need="rw", scope="rows", params=[SESSION]),
        Action(id="check_delete", label="삭제", need="rw", scope="rows"),
        Action(id="set_auto_schedule", label="자동일정", need="rw", scope="doc", params=[F("on", "자동일정 사용", "check")]),
        Action(id="forecast_to_plan", label="예상일정 반영", need="rw", scope="rows"),
        Action(id="cancel_catchup", label="계획 변경안 취소", need="rw", scope="doc", ask="Catch-Up Plan과의 연결을 끊습니다. 계속하시겠습니까?"),
    ]

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW", partner_ok=True)
        p = project_of(s, pjt_seq)
        tasks = load_tasks(s, pjt_seq)
        access = my_access(s, p, ctx.user.user_seq, tasks)
        rows = task_rows(s, p, user_seq=ctx.user.user_seq, access=access, flt=cond)
        head = project_head(s, p, user_seq=ctx.user.user_seq, access=access, tasks=tasks, rows=rows)
        chk = check_baseline(s, pjt_seq=pjt_seq)
        head["warnings"], head["blocking"] = chk["warnings"], chk["blocking"]
        return {"head": head, "sheets": {"tasks": {"rows": rows}, "deps": {"rows": dep_rows(s, pjt_seq)}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        h = head or {}
        pjt_seq = _pjt_of(h, [], {})
        res = self._save(ctx, pjt_seq, h.get("session_id"), sheets.get("tasks") or [], sheets.get("deps") if "deps" in sheets else None)
        return {"key": {"pjt_seq": pjt_seq}, "message": self._save_message(res)}

    def _save_message(self, res: dict) -> str:
        msg = f"저장했습니다. (추가 {res['added']}, 변경 {res['updated']}, 삭제 {res['deleted']})"
        if res.get("warnings"):
            msg += f" 경고 {len(res['warnings'])}건이 있습니다."
        return msg

    def _save(self, ctx: ScreenContext, pjt_seq: int, session_id, tasks: list[dict], deps: list[dict] | None) -> dict:
        s = ctx.session
        self.require_project(ctx, pjt_seq, "WB_EDIT")
        root = next((t for t in load_tasks(s, pjt_seq) if t.parent_seq is None), None)
        rows, index = [], []
        for i, r in enumerate(tasks):
            if r.get("_state") == "D" or (root is not None and r.get("task_key") == root.task_key):
                continue
            rows.append({k: v for k, v in r.items() if k != "_state"})
            index.append(i)
        dep_rows_in = None
        if deps is not None:
            dep_rows_in = [{"pred": d.get("pred") or d.get("pred_key"), "succ": d.get("succ") or d.get("succ_key"),
                            "dep_type": d.get("dep_type") or "FS", "lag_days": d.get("lag_days") or 0} for d in deps if d.get("_state") != "D"]
        try:
            return save_tasks(s, pjt_seq=pjt_seq, rows=rows, deps=dep_rows_in, user_seq=ctx.user.user_seq, session_id=session_id or None)
        except Invalid as e:  # 엔진의 `rows` 번호를 화면이 보낸 `tasks` 순서로 되돌린다
            errs = [FieldError("tasks" if x.block == "rows" else x.block, index[x.row] if x.block == "rows" and x.row is not None and x.row < len(index) else x.row,
                               x.field, x.message) for x in e.errors]
            raise Invalid(e.message, errs, **e.extra) from None

    def action_save_wbs(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = _pjt_of(key, rows, params)
        res = self._save(ctx, pjt_seq, params.get("session_id"), rows or [], params.get("deps"))
        return {"message": self._save_message(res), "result": res, "key": {"pjt_seq": pjt_seq}}

    # ---------------------------------------------------------------- 잠금
    def action_lock_acquire(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = _pjt_of(key, rows, params)
        self.require_project(ctx, pjt_seq, "WB_EDIT")
        r = acquire_lock(ctx.session, pjt_seq=pjt_seq, user_seq=ctx.user.user_seq, session_id=params.get("session_id") or None,
                         take_over=bool(params.get("take_over")))
        if not r["ok"]:
            if r["error"] == "locked":
                raise Conflict(f"{r['locked_name']}님이 {r['locked_since']:%Y-%m-%d %H:%M}부터 편집 중입니다.", code="locked",
                               locked_by=r["locked_by"], locked_name=r["locked_name"], locked_since=_iso(r["locked_since"]))
            raise Conflict("같은 사람의 다른 창이 편집 중입니다. 다른 창의 편집을 가져올까요?", code="other_window", locked_by=r["locked_by"],
                           locked_since=_iso(r["locked_since"]))
        from ..wbsview import lock_view

        return {"message": "편집을 시작했습니다.", "result": {**r, "lock": lock_view(ctx.session, pjt_seq, ctx.user.user_seq)}}

    def action_lock_heartbeat(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = _pjt_of(key, rows, params)
        return {"message": "", "result": heartbeat(ctx.session, pjt_seq=pjt_seq, user_seq=ctx.user.user_seq, session_id=params.get("session_id") or None)}

    def action_lock_release(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        pjt_seq = _pjt_of(key, rows, params)
        ok = release_lock(s, pjt_seq=pjt_seq, user_seq=ctx.user.user_seq, session_id=params.get("session_id") or None)
        if ok and params.get("discard"):
            cancel_plan_draft(s, pjt_seq=pjt_seq)  # 저장하지 않고 끝내면 Catch-Up 연결이 사라진다(7.18절)
        return {"message": "편집을 끝냈습니다." if ok else "편집 중이 아닙니다.", "result": {"released": ok}}

    def action_lock_force(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = _pjt_of(key, rows, params)
        self.require_project(ctx, pjt_seq, "PJ_VIEW")  # 볼 수 없는 프로젝트의 잠금은 시스템 관리자도 못 푼다(01 8.6절)
        r = force_release(ctx.session, pjt_seq=pjt_seq, by_user_seq=ctx.user.user_seq)  # PM·SYSADMIN 판정은 엔진이 한다
        return {"message": "편집 잠금을 풀었습니다." if r["released"] else "풀 잠금이 없습니다.", "result": r}

    # ---------------------------------------------------------------- 삭제 점검·자동일정·예상일정 반영·Catch-Up
    def action_check_delete(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = _pjt_of(key, rows, params)
        self.require_project(ctx, pjt_seq, "WB_EDIT")
        keys = [r["task_key"] for r in rows or [] if r.get("task_key")]
        if not keys:
            raise Invalid("지울 행을 고르십시오.")
        res = check_delete(ctx.session, pjt_seq=pjt_seq, task_keys=keys)
        msg = "삭제할 수 있습니다." if res["ok"] else "지울 수 없는 작업이 있습니다: " + "; ".join(f"ID {b['disp_id']} {b['text']}" for b in res["blocked"])
        return {"message": msg, "result": res}

    def _pm_only(self, ctx: ScreenContext, pjt_seq: int) -> None:
        s = ctx.session
        self.require_project(ctx, pjt_seq, "WB_EDIT")
        p = project_of(s, pjt_seq)
        acc = my_access(s, p, ctx.user.user_seq)
        if not acc["is_pm"]:
            raise Forbidden("프로젝트 PM만 할 수 있습니다.")
        if acc["closed"]:
            raise Conflict("홀드·종료된 프로젝트는 편집할 수 없습니다.", code="project_closed")

    def action_set_auto_schedule(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        pjt_seq = _pjt_of(key, rows, params)
        self._pm_only(ctx, pjt_seq)
        lk = lock_status(s, pjt_seq=pjt_seq)
        if lk is not None and lk["user_seq"] != ctx.user.user_seq:
            raise Conflict(f"{lk['user_name']}님이 편집 중입니다. 편집이 끝난 뒤 바꾸십시오.", code="locked")
        p = project_of(s, pjt_seq)
        on = bool(params.get("on"))
        if bool(p.auto_schedule_yn) != on:
            History(s, pjt_seq, ctx.user.user_seq, "화면").add("프로젝트 정보", "자동일정", before="사용" if p.auto_schedule_yn else "미사용",
                                                              after="사용" if on else "미사용")
            p.auto_schedule_yn = on
            s.flush()
        return {"message": "자동일정을 " + ("켰습니다." if on else "껐습니다."), "result": {"auto_schedule_yn": on}}

    def action_forecast_to_plan(self, ctx: ScreenContext, key, rows, params) -> dict:
        """7.5절: 고른 미완료 말단(없으면 전체)의 계획을 예상으로. 진행 중이면 계획완료만, 시작 전이면 계획시작·계획완료. 저장하지 않는다."""
        from ..common import children_map, is_done, is_work_leaf, type_cds

        s = ctx.session
        pjt_seq = _pjt_of(key, rows, params)
        self._pm_only(ctx, pjt_seq)
        lk = lock_status(s, pjt_seq=pjt_seq)
        if lk is None or lk["user_seq"] != ctx.user.user_seq:
            raise Conflict("편집 중에만 쓸 수 있습니다. [편집]을 눌러 잠금을 잡으십시오.", code="lock_required")
        tasks = load_tasks(s, pjt_seq)
        ch, types = children_map(tasks), type_cds(s)
        want = {r["task_key"] for r in rows or [] if r.get("task_key")}
        out = []
        for t in tasks:
            if (want and t.task_key not in want) or not is_work_leaf(t, ch, types) or is_done(t) or t.fc_to is None:
                continue
            new_from = t.plan_from if t.act_from is not None else (t.fc_from or t.plan_from)
            new_to = t.fc_to
            if (new_from, new_to) != (t.plan_from, t.plan_to):
                out.append({"task_key": t.task_key, "disp_id": t.disp_id, "plan_from": new_from, "plan_to": new_to})
        out.sort(key=lambda r: r["disp_id"] or 0)
        return {"message": f"{len(out)}건의 계획을 예상 일정으로 바꿨습니다. [저장]해야 반영됩니다.", "result": {"rows": out, "count": len(out)}}

    def action_cancel_catchup(self, ctx: ScreenContext, key, rows, params) -> dict:
        pjt_seq = _pjt_of(key, rows, params)
        self.require_project(ctx, pjt_seq, "WB_EDIT")
        if not cancel_plan_draft(ctx.session, pjt_seq=pjt_seq):
            raise Conflict("연결된 Catch-Up Plan이 없습니다.")
        return {"message": "Catch-Up Plan 연결을 끊었습니다. Catch-Up Plan은 승인 상태로 남습니다.", "result": {"cancelled": True}}

    # ---------------------------------------------------------------- Jump
    def jump_open_detail(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업을 고르십시오.")
        r = rows[0]
        s = ctx.session
        from ..models import WbTask

        t = s.get(WbTask, int(r["task_seq"]))
        if t is None:
            raise Invalid("작업을 찾을 수 없습니다.")
        need_project(ctx, t.pjt_seq, "PJ_VIEW", partner_ok=True)
        lk = lock_status(s, pjt_seq=t.pjt_seq)
        mode = "edit" if lk is not None and lk["user_seq"] == ctx.user.user_seq else "view"
        return {"program_id": "02-07", "key": {"task_seq": t.task_seq, "task_key": t.task_key, "mode": mode}}

    def jump_to_template(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        pjt_seq = _pjt_of({}, rows, {})
        self._pm_only(ctx, pjt_seq)
        return {"program_id": "02-08", "cond": {"pjt_seq": pjt_seq}}

    def _baseline_jump(self, ctx: ScreenContext, rows: list[dict], kind: str) -> dict:
        pjt_seq = _pjt_of({}, rows, {})
        need_project(ctx, pjt_seq, "WB_BASELINE")
        return {"program_id": "02-09", "cond": {"pjt_seq": pjt_seq, "kind": kind}}

    def jump_to_baseline_init(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._baseline_jump(ctx, rows, "초기")

    def jump_to_baseline_change(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._baseline_jump(ctx, rows, "변경")

    def jump_to_compare(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        pjt_seq = _pjt_of({}, rows, {})
        need_project(ctx, pjt_seq, "PJ_VIEW", partner_ok=True)
        return {"program_id": "02-10", "cond": {"pjt_seq": pjt_seq}}
