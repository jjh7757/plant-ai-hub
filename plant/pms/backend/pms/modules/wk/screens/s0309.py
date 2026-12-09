"""03-09 Catch-Up Plan 창 (설계서 03 5.9절, 4.5·7.11절, 8.2절) — 입력 화면. 메뉴에 없다(03-08 `PIN14`에서 연다).

머리 + 시트 셋: `sheet1` 대상 작업(추적 표), `sheet2` 조치 항목, `sheet3` 이력. 키 `{catchup_seq}`(조회조건 `catchup_seq`도 된다). 조회조건에 `pjt_seq`만 주면 새 문서의 빈 머리를 돌려주고
`저장`(머리에 `catchup_seq` 없음)이 새 Catch-Up Plan(`작성중`, `CU-001`)을 만든다. 03-08의 `Catch-Up Plan 등록` 버튼은 제목·방안을 받아 바로 만들고 이 화면을 연다.

- `만회 목표일`은 비워 두면 대상 중 가장 늦은 만회 후 계획완료로 채우고, 승인요청 때 검사한다(그래서 저장 때는 필수로 막지 않는다. 03 12절).
- 머리의 `can_*`·`request_label`(승인요청/확정)은 버튼을 켜고 끄는 값이다. 서버는 버튼과 상관없이 매번 다시 검사한다(PM·PMO·상태).
- 대상 작업 시트: 작업은 새 줄에서만 고른다(`task_seq`의 선택지는 조회 응답의 `sheets.sheet1.columns`). `link_overrun`(Over-run 연결)을 켜면 그 작업의 유효 Over-run을
  이 Catch-Up Plan에 묶는다(Over-run 상태 `만회계획`). 새 줄은 유효 Over-run이 있으면 기본으로 켠다. 만회 후 계획(`new_from`·`new_to`)은 필수.
- 조치 시트: PM이 줄을 더하고 고친다. 조치 담당자는 자기 줄의 상태·비고만 바꿀 수 있다(5.9절 `3100. 담당자도 바꿀 수 있다`).
- 버튼: `승인요청`(PMO가 없으면 `확정`) · `승인` · `반려`(PMO) · `계획 변경안 열기`(응답 `open_url`) · `완료` · `취소`. 닫기는 화면 틀이 한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import FieldError, Forbidden, Invalid
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from .. import catchup, overrun
from ..common import children_map, gate_task_seqs, is_leaf, load_tasks, nm, project_of, title_of, type_cds, user_names
from ..models import WkCatchup, WkOverrun

HEAD = [
    F("catchup_seq", "Catch-Up Plan", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트", readonly=True),
    F("catchup_no", "번호", readonly=True), F("title", "제목", required=True), F("status_cd", "상태", "code", major="3090", readonly=True),
    F("owner_seq", "책임자", "help", help="user", required=True),
    F("method_cd", "만회 방안", "code", major="3080", required=True), F("method_text", "방안 설명", "textarea"),
    F("cause_text", "원인 요약", "textarea"), F("target_finish", "만회 목표일", "date"),
    F("deliv_impact_yn", "납기 영향", "check", required=True), F("deliv_units", "영향 호기"), F("deliv_nego_yn", "발주처 납기 협의 필요", "check"),
    F("approver_text", "승인자", readonly=True), F("decide_text", "승인 의견", "textarea", readonly=True), F("decided_at", "승인일", "datetime", readonly=True),
    F("applied_text", "계획 반영", readonly=True), F("result_cd", "결과", "code", major="3110", readonly=True), F("closed_at", "완료일·취소일", "datetime", readonly=True),
    F("cancel_text", "취소 사유", readonly=True),
    F("request_label", "승인요청 버튼 이름", readonly=True, hidden=True), F("can_edit", "고칠 수 있음", "check", readonly=True, hidden=True),
    F("can_request", "승인요청 가능", "check", readonly=True, hidden=True), F("can_approve", "승인·반려 가능", "check", readonly=True, hidden=True),
    F("can_open_draft", "계획 변경안 열기 가능", "check", readonly=True, hidden=True), F("can_complete", "완료 가능", "check", readonly=True, hidden=True),
    F("can_cancel", "취소 가능", "check", readonly=True, hidden=True), F("applied", "반영됨", "check", readonly=True, hidden=True),
]
TASK_COLS = [
    F("task_seq", "작업", "select", key_edit=True, width=260), F("pjt_seq", "프로젝트", "int", hidden=True), F("overrun_seq", "Over-run", "int", hidden=True),
    F("link_overrun", "Over-run 연결", "check", width=80), F("overrun_text", "Over-run 예상 완료", readonly=True, width=120),
    F("cur_from", "현재 계획 시작", "date", readonly=True, width=100), F("cur_to", "현재 계획 완료", "date", readonly=True, width=100),
    F("new_from", "만회 후 계획 시작", "date", required=True, width=110), F("new_to", "만회 후 계획 완료", "date", required=True, width=110),
    F("fc_finish", "넣을 때 예상 완료", "date", readonly=True, width=110), F("cut_days", "단축 일수", "int", readonly=True, width=70),
    F("applied_from", "반영된 계획 시작", "date", readonly=True, width=110), F("applied_to", "반영된 계획 완료", "date", readonly=True, width=110),
    F("blocker_text", "원인", readonly=True, width=110), F("act_to", "실적 완료", "date", readonly=True, width=100),
    F("achieved_yn", "달성", "check", readonly=True, width=60),
]
ACTION_COLS = [
    F("serl", "순번", "int", hidden=True), F("action_text", "조치 내용", required=True, width=300), F("owner_seq", "담당자", "help", help="user", required=True),
    F("due_date", "기한", "date", required=True, width=100), F("cut_days", "단축 기대 일수", "int", width=80), F("status_cd", "상태", "code", major="3100", width=80),
    F("done_date", "완료일", "date", readonly=True, width=100), F("note", "비고", width=200),
]
LOG_COLS = [F("acted_at", "일시", "datetime", readonly=True), F("actor_name", "처리자", readonly=True), F("action", "처리", readonly=True),
            F("comment", "의견", readonly=True)]


HEAD_FIELDS = ("title", "owner_seq", "method_cd", "method_text", "cause_text", "target_finish", "deliv_impact_yn", "deliv_units", "deliv_nego_yn")


def _bool(v) -> bool:
    return v not in (None, "", 0, "0", False, "false", "False")


@screen("03-09")
class CatchupScreen(PmsScreen):
    module = "wk"
    menu_cd = "PIN14"
    name = "Catch-Up Plan"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("catchup_seq", "Catch-Up Plan", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True)]
    head = Head(key=["catchup_seq"], fields=HEAD)
    sheets = [
        Sheet(id="sheet1", label="대상 작업", key=["task_seq"], columns=TASK_COLS, editable=True, row_add=True, row_delete=True),
        Sheet(id="sheet2", label="조치 항목", key=["serl"], columns=ACTION_COLS, editable=True, row_add=True, row_delete=True),
        Sheet(id="sheet3", label="이력", key=[], columns=LOG_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [
        Action(id="request", label="승인요청", need="rw", scope="doc", ask="승인요청하시겠습니까? PMO가 없으면 바로 확정됩니다."),
        Action(id="approve", label="승인", need="rw", scope="doc", params=[F("text", "승인 의견", "textarea")]),
        Action(id="reject", label="반려", need="rw", scope="doc", params=[F("text", "반려 사유", "textarea", required=True)]),
        Action(id="open_draft", label="계획 변경안 열기", need="rw", scope="doc"),
        Action(id="complete", label="완료", need="rw", scope="doc", ask="이 Catch-Up Plan을 완료하시겠습니까?"),
        Action(id="cancel", label="취소", need="rw", scope="doc", params=[F("text", "취소 사유", "textarea", required=True)]),
    ]

    # ---- 조회 ----
    def _head(self, s, c: WkCatchup, uid: int) -> dict:
        p = project_of(s, c.pjt_seq)
        st = nm(c.status_cd)
        pm, pmo = uid == p.pm_user_seq, bool(p.pmo_user_seq) and uid == p.pmo_user_seq
        applied = c.applied_at is not None
        live = st in ("작성중", "승인요청", "반려", "진행")
        appr = user_names(s, [c.approver_seq or p.pmo_user_seq]).get(c.approver_seq or p.pmo_user_seq) if (c.approver_seq or p.pmo_user_seq) else None
        row = {
            "catchup_seq": c.catchup_seq, "pjt_seq": c.pjt_seq, "pjt_name": p.pjt_name, "catchup_no": c.catchup_no, "title": c.title,
            "status_cd": c.status_cd, "owner_seq": c.owner_seq, "method_cd": c.method_cd, "method_text": c.method_text, "cause_text": c.cause_text,
            "target_finish": c.target_finish, "deliv_impact_yn": bool(c.deliv_impact_yn), "deliv_units": c.deliv_units, "deliv_nego_yn": bool(c.deliv_nego_yn),
            "approver_text": appr or "없음 (PM 확정)", "decide_text": c.decide_text, "decided_at": c.decided_at,
            "applied_text": f"{c.applied_at:%Y-%m-%d %H:%M}, {c.applied_bl_no}" if applied else "", "result_cd": c.result_cd, "closed_at": c.closed_at,
            "cancel_text": c.cancel_text, "request_label": "승인요청" if p.pmo_user_seq else "확정", "applied": applied,
            "can_edit": pm and live, "can_request": pm and st in ("작성중", "반려"), "can_approve": pmo and st == "승인요청",
            "can_open_draft": pm and st == "진행" and not applied, "can_complete": pm and st == "진행", "can_cancel": pm and st in ("작성중", "반려", "진행"),
        }
        fill_help(s, [row], "owner_seq", "user")
        return row

    def _task_options(self, s, pjt_seq: int, keep: set[int]) -> list[dict]:
        """대상으로 고를 수 있는 작업: 말단·게이트 아님·완료 아님(이미 든 작업은 그대로). 지연 작업이나 열린 Over-run이 있는 작업을 먼저 보인다."""
        from ..models import WkTaskState

        tasks = load_tasks(s, pjt_seq)
        ch = children_map(tasks)
        types = type_cds(s)
        gates = gate_task_seqs(s, pjt_seq)
        states = {x.task_seq: x for x in s.scalars(select(WkTaskState).where(WkTaskState.pjt_seq == pjt_seq))}
        opens = {o.task_seq for o in s.scalars(select(WkOverrun).where(WkOverrun.pjt_seq == pjt_seq, WkOverrun.status_cd.in_(overrun.open_codes(s))))}
        out = []
        for t in tasks:
            eligible = is_leaf(t, ch, types) and t.task_seq not in gates and (t.done_rate or 0) < 100
            if not eligible and t.task_seq not in keep:
                continue
            st = states.get(t.task_seq)
            first = t.task_seq in opens or (st is not None and nm(st.status_cd) == "지연")
            out.append((0 if first else 1, t.task_seq, {"value": t.task_seq, "label": title_of(s, t) + (" (지연·Over-run)" if first else "")}))
        out.sort(key=lambda x: (x[0], x[1]))
        return [o[2] for o in out]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("catchup_seq") or cond.get("catchup_seq")
        uid = ctx.user.user_seq
        if not seq:
            pjt = cond.get("pjt_seq")
            if not pjt:
                return {"head": None, "sheets": {}}
            self.require_project(ctx, int(pjt), "WK_DELAY_VIEW")
            p = project_of(s, int(pjt))
            head = {"catchup_seq": None, "pjt_seq": p.pjt_seq, "pjt_name": p.pjt_name, "catchup_no": "", "title": "", "status_cd": None,
                    "owner_seq": p.pm_user_seq, "deliv_impact_yn": False, "deliv_nego_yn": False, "approver_text": "" if p.pmo_user_seq else "없음 (PM 확정)",
                    "request_label": "승인요청" if p.pmo_user_seq else "확정", "can_edit": uid == p.pm_user_seq}
            fill_help(s, [head], "owner_seq", "user")
            return {"head": head, "sheets": {"sheet1": {"rows": [], "columns": self._cols(self._task_options(s, p.pjt_seq, set()))},
                                             "sheet2": {"rows": []}, "sheet3": {"rows": []}}}
        c = catchup.get(s, int(seq))
        self.require_project(ctx, c.pjt_seq, "WK_DELAY_VIEW")
        p = project_of(s, c.pjt_seq)
        tasks = catchup.targets_of(s, c.catchup_seq)
        by_task = {t.task_seq: t for t in load_tasks(s, c.pjt_seq)}
        from ..common import blockers

        blk = blockers(s, [t.task_key for t in tasks])
        ovs = {o.overrun_seq: o for o in s.scalars(select(WkOverrun).where(WkOverrun.overrun_seq.in_([t.overrun_seq for t in tasks if t.overrun_seq] or [-1])))}
        rows1 = []
        for t in tasks:
            b = blk.get(t.task_key) or {}
            o = ovs.get(t.overrun_seq)
            txt = " · ".join(x for x in ([f"NCR {len(b['ncrs'])}"] if b.get("ncrs") else []) + ([f"자재 {len(b['mats'])}"] if b.get("mats") else []))
            rows1.append({"task_seq": t.task_seq, "pjt_seq": c.pjt_seq, "overrun_seq": t.overrun_seq, "link_overrun": o is not None,
                          "overrun_text": f"{t.overrun_finish:%Y-%m-%d} ({nm(o.status_cd)})" if (o and t.overrun_finish) else "",
                          "cur_from": t.cur_from, "cur_to": t.cur_to, "new_from": t.new_from, "new_to": t.new_to, "fc_finish": t.fc_finish,
                          "cut_days": t.cut_days, "applied_from": t.applied_from, "applied_to": t.applied_to, "blocker_text": txt, "act_to": t.act_to,
                          "achieved_yn": t.achieved_yn})
        rows2 = [{"serl": a.serl, "action_text": a.action_text, "owner_seq": a.owner_seq, "due_date": a.due_date, "cut_days": a.cut_days, "status_cd": a.status_cd,
                  "done_date": a.done_date, "note": a.note} for a in catchup.actions_of(s, c.catchup_seq)]
        fill_help(s, rows2, "owner_seq", "user")
        logs = catchup.logs_of(s, c.catchup_seq)
        names = user_names(s, [g.actor_seq for g in logs])
        rows3 = [{"acted_at": g.acted_at, "actor_name": names.get(g.actor_seq, "시스템") if g.actor_seq else "시스템", "action": g.action, "comment": g.comment} for g in logs]
        keep = {t.task_seq for t in tasks}
        return {"head": self._head(s, c, uid), "sheets": {"sheet1": {"rows": rows1, "columns": self._cols(self._task_options(s, c.pjt_seq, keep))},
                                                          "sheet2": {"rows": rows2}, "sheet3": {"rows": rows3}}}

    @staticmethod
    def _cols(options: list[dict]) -> list[dict]:
        """이 응답에 한해 대상 작업 시트의 열 정의: `task_seq`에 선택지를 담는다(규격 2.5절 응답의 `columns`)."""
        cols = []
        for c in TASK_COLS:
            d = c.model_dump(by_alias=True, exclude_none=True)
            if c.name == "task_seq":
                d["options"] = options
            cols.append(d)
        return cols

    # ---- 저장: 머리·대상 작업·조치 ----
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        s = ctx.session
        uid = ctx.user.user_seq
        head = head or {}
        seq = head.get("catchup_seq")
        if not seq:
            pjt = head.get("pjt_seq")
            if not pjt:
                raise Invalid("프로젝트를 정해야 합니다.")
            self.require_project(ctx, int(pjt), "WK_DELAY_VIEW")
            c = catchup.create(s, pjt_seq=int(pjt), user_seq=uid, title=head.get("title"),
                               head={k: head[k] for k in HEAD_FIELDS if k in head and k != "title"})
            seq = c.catchup_seq
            msg = f"Catch-Up Plan {c.catchup_no}을(를) 만들었습니다."
            fresh = True
        else:
            fresh, msg = False, "저장했습니다."
        c = catchup.get(s, int(seq))
        p = project_of(s, c.pjt_seq)
        self.require_project(ctx, c.pjt_seq, "WK_DELAY_VIEW")
        is_pm = uid == p.pm_user_seq
        fields = {k: head[k] for k in HEAD_FIELDS if k in head}
        tasks, idx = self._task_rows(s, c, sheets.get("sheet1") or [])
        dirty = (not fresh) and self._dirty(c, fields)
        if (dirty or tasks is not None) and not is_pm:
            raise Forbidden("프로젝트의 PM만 할 수 있습니다.")
        try:
            if dirty or tasks is not None:
                catchup.save(s, catchup_seq=c.catchup_seq, user_seq=uid, head=fields if dirty else None, tasks=tasks)
        except Invalid as e:
            raise Invalid(e.message, [FieldError(f.block, idx[f.row] if (f.block == "sheet1" and f.row is not None and f.row < len(idx)) else f.row, f.field, f.message)
                                      for f in e.errors] or None) from None
        self._save_actions(s, c, uid, is_pm, sheets.get("sheet2") or [])
        return {"key": {"catchup_seq": c.catchup_seq}, "message": msg}

    @staticmethod
    def _dirty(c: WkCatchup, h: dict) -> bool:
        """머리가 저장된 값과 다른가(같으면 저장하지 않는다. PM이 아닌 사람이 조치 상태만 고칠 때 머리가 함께 온다)."""
        def norm(v):
            if v in (None, ""):
                return None
            if isinstance(v, bool):
                return v
            return v.isoformat() if hasattr(v, "isoformat") else str(v)

        for k, v in h.items():
            cur = getattr(c, k)
            if k in ("deliv_impact_yn", "deliv_nego_yn"):
                if _bool(v) != bool(cur):
                    return True
            elif norm(v) != norm(cur):
                return True
        return False

    def _task_rows(self, s, c: WkCatchup, changed: list[dict]):
        """시트에서 온 바뀐 줄(`A`·`U`·`D`)을 지금 대상 표에 얹어 전체 표를 만든다. 반환: (전체 표, 전체 표의 줄 → 요청 줄 번호)."""
        cur = {t.task_seq: {"task_seq": t.task_seq, "new_from": t.new_from, "new_to": t.new_to} for t in catchup.targets_of(s, c.catchup_seq)}
        origin: dict[int, int] = {}
        touched = False
        for i, r in enumerate(changed):
            state = r.get("_state")
            if state not in ("A", "U", "D") or not r.get("task_seq"):
                continue
            seq = int(r["task_seq"])
            touched = True
            if state == "D":
                cur.pop(seq, None)
                continue
            row = {"task_seq": seq, "new_from": r.get("new_from"), "new_to": r.get("new_to")}
            link = _bool(r["link_overrun"]) if "link_overrun" in r else (state == "A")
            if state == "A" or "link_overrun" in r:
                eff = overrun.effective_of_task(s, seq)
                row["overrun_seq"] = eff.overrun_seq if (link and eff is not None and eff.catchup_seq in (None, c.catchup_seq)) else None
            cur[seq] = {**cur.get(seq, {}), **row}
            origin[seq] = i
        if not touched:
            return None, []
        full = list(cur.values())
        return full, [origin.get(r["task_seq"], 0) for r in full]

    def _save_actions(self, s, c: WkCatchup, uid: int, is_pm: bool, rows: list[dict]) -> None:
        up, dels = [], []
        for r in rows:
            state = r.get("_state")
            if state == "D" and r.get("serl"):
                dels.append(int(r["serl"]))
            elif state in ("A", "U"):
                up.append(r)
        if not (up or dels):
            return
        if is_pm:
            catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=uid, upsert=up, delete_serls=dels)
            return
        for r in up:  # 조치 담당자: 자기 줄의 상태·비고만
            if r.get("serl") and r.get("_state") == "U":
                catchup.set_action_status(s, catchup_seq=c.catchup_seq, serl=int(r["serl"]), user_seq=uid, status=r.get("status_cd"), note=r.get("note"))
            else:
                raise Forbidden("조치 항목은 PM만 더할 수 있습니다.")
        if dels:
            raise Forbidden("조치 항목은 PM만 지울 수 있습니다.")

    # ---- 버튼 ----
    def _seq(self, ctx: ScreenContext, key) -> int:
        seq = (key or {}).get("catchup_seq")
        if not seq:
            raise Invalid("Catch-Up Plan을 먼저 저장하십시오.")
        c = catchup.get(ctx.session, int(seq))
        self.require_project(ctx, c.pjt_seq, "WK_DELAY_VIEW")
        return c.catchup_seq

    def action_request(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        c = catchup.request_approval(ctx.session, catchup_seq=self._seq(ctx, key), user_seq=ctx.user.user_seq)
        return {"message": "확정했습니다." if nm(c.status_cd) == "진행" else "승인요청했습니다.", "result": {"status": nm(c.status_cd)}}

    def action_approve(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        c = catchup.approve(ctx.session, catchup_seq=self._seq(ctx, key), user_seq=ctx.user.user_seq, text=params.get("text"))
        return {"message": "승인했습니다.", "result": {"status": nm(c.status_cd)}}

    def action_reject(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        c = catchup.reject(ctx.session, catchup_seq=self._seq(ctx, key), user_seq=ctx.user.user_seq, text=params.get("text") or "")
        return {"message": "반려했습니다.", "result": {"status": nm(c.status_cd)}}

    def action_open_draft(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        res = catchup.open_draft(ctx.session, catchup_seq=self._seq(ctx, key), user_seq=ctx.user.user_seq)
        warn = res.get("warnings") or []
        msg = "WBS 편집 화면에 만회 후 계획을 넣어 열었습니다. 확인하고 저장한 뒤 변경계획을 저장하십시오."
        if warn:
            msg += " 넣지 못한 작업: " + "; ".join(f"{w.get('task_key')} ({w.get('reason')})" for w in warn)
        return {"message": msg, "open_url": res.get("url"), "result": {"url": res.get("url"), "warnings": warn}}

    def action_complete(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        c = catchup.complete(ctx.session, catchup_seq=self._seq(ctx, key), user_seq=ctx.user.user_seq)
        return {"message": f"완료했습니다. 결과: {code_name(c.result_cd)}", "result": {"result": code_name(c.result_cd)}}

    def action_cancel(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        c = catchup.cancel(ctx.session, catchup_seq=self._seq(ctx, key), user_seq=ctx.user.user_seq, text=params.get("text") or "")
        return {"message": "취소했습니다.", "result": {"status": nm(c.status_cd)}}
