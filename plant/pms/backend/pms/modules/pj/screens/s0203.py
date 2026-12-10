"""02-03 요약정보 (설계서 02 5.2절, 7.11절, 9.1절) — 프로젝트 안 화면. 메뉴 `PIN01`(협력업체도 연다: 8.3절 `PJ_VIEW` △ "요약정보·작업만").

머리 + 시트 여러 개로 틀에 얹는다.

| 구역 | 구현 |
|---|---|
| 맨 위 띠(조건부) | 머리 `erp_change_pending`·`erp_change_text`("ERP 차수 nn이 반영되었습니다: … 일정을 검토하세요")와 처리 버튼 `[확인]`(PM만. 히스토리 `연동`으로 남는다) |
| 구역 1 프로젝트 정보 | 머리의 칸들(프로젝트 명·PM·실적공수(06 `rs_pjt_mh`)·STAGE 주요, Key Task·참여자·계획기간·현재 STAGE·진도율·프로젝트번호·차수·매출처·호기 수·상태·진척) |
| 구역 2 STAGE 카드 | 시트 `cards`(공용 부품 `stage_cards`). 카드를 누르면 그 STAGE의 구역 3으로 바뀐다(`select_query`, 키 `stage_seq`) |
| 구역 3 주요·KEY TASK 표 | 시트 `key_tasks`(공용 부품 `key_task_table`). 기본은 현재 STAGE. 설계서의 `작업정보`(02-07을 여는 단추) 열은 02-07 화면이 생길 때 더한다 — `task_seq`·`task_key`는 숨은 열로 준다 |
| 구역 4 도넛 | `task_status`(03이 판정한 말단 작업 상태별 건수), `issue_by_status`·`issue_by_type`(04 `issue_summary`) — 도넛을 그리는 것은 화면 앱이고 이 시트가 그 자료다 |
| 구역 5 호기별 진행 | 시트 `units`(05 `list_units` + 02 `unit_forecast` + 그 호기 행의 계획 기간 가중 평균 제작 완료율) |
| 조기 경보 띠 | 두지 않는다(06-02) |

계획 %는 03 `wk_project_delay_get`의 기준선 계획 진척률, 실적 %는 PROJECT 행 완료율이다. 03·04·05·06이 없거나 값이 없으면 해당 칸은 비운다(`—`).
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid
from plant_common.screen import Action, F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..common import children_map, is_done, is_work_leaf, load_tasks, type_cds
from ..history import History
from ...sy.models import SyUser
from ..inner import PJT_COND, project_or_404
from ..models import PjErpEvent, PjTeam, WbTask
from ..services import key_task_table, stage_cards, unit_forecast

HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("erp_change_pending", "ERP 변경 확인 대기", "check", readonly=True, hidden=True),
    F("erp_change_text", "ERP 변경", "textarea", readonly=True),
    F("pjt_name", "프로젝트 명", readonly=True),
    F("pm_name", "PM", readonly=True),
    F("act_mh_text", "실적공수", readonly=True),
    F("key_task_text", "STAGE 주요, Key Task", readonly=True),
    F("member_cnt", "참여자", "int", readonly=True),
    F("plan_period", "계획기간", readonly=True),
    F("current_stage", "현재 STAGE", readonly=True),
    F("stage_rate", "현재 STAGE 진도율", "rate", readonly=True),
    F("erp_pjt_no", "프로젝트번호", readonly=True),
    F("erp_rev", "차수", readonly=True),
    F("cust_name", "매출처", readonly=True),
    F("unit_cnt", "호기 수", "int", readonly=True),
    F("status_cd", "상태", "code", major="2001", readonly=True),
    F("plan_rate", "계획 %", "rate", readonly=True),
    F("act_rate", "실적 %", "rate", readonly=True),
    F("key_stage_name", "(단계명) STAGE 주요, KEY TASK 현황", readonly=True),
]
CARD_COLS = [
    F("stage_seq", "STAGE", "int", hidden=True),
    F("stage_order", "STAGE", "int", readonly=True, width=60),
    F("stage_name", "단계명", readonly=True, width=110),
    F("phase", "진행", readonly=True, width=60),
    F("is_current", "진행중", "check", readonly=True, width=60),
    F("done_date", "완료일", "date", readonly=True, width=100),
    F("plan_to", "계획일", "date", readonly=True, width=100),
    F("fc_to", "예상일", "date", readonly=True, width=100),
    F("late_days", "지연일수", "int", readonly=True, width=70),
    F("done_rate", "진도율", "rate", readonly=True, width=70),
    F("gate", "게이트", readonly=True, width=150),
    F("gate_status", "게이트 상태", readonly=True, width=90),
]
KEY_COLS = [
    F("task_seq", "작업", "int", hidden=True),
    F("task_key", "작업 키", hidden=True),
    F("task_name", "작업", readonly=True, width=200),
    F("status", "상태", readonly=True, width=70),
    F("task_flag", "유형", readonly=True, width=60),
    F("assignee", "담당자", readonly=True, width=100),
    F("plan_from", "계획시작일", "date", readonly=True, width=100),
    F("plan_to", "계획완료일", "date", readonly=True, width=100),
    F("plan_days", "계획기간", "int", readonly=True, width=70),
    F("act_from", "실적시작일", "date", readonly=True, width=100),
    F("act_to", "실적완료일", "date", readonly=True, width=100),
    F("act_days", "실적기간", "int", readonly=True, width=70),
    F("done_rate", "완료율", "rate", readonly=True, width=70),
    F("is_gate", "게이트 작업", "check", readonly=True, hidden=True),
    F("task_info", "작업정보", readonly=True, width=60),  # 행을 두 번 누르거나 [작업 상세] Jump로 02-07을 연다
]
TASK_STATUS_COLS = [F("status", "상태", readonly=True), F("cnt", "건수", "int", readonly=True)]
ISSUE_COLS = [F("code_cd", "코드", hidden=True), F("name", "구분", readonly=True), F("cnt", "건수", "int", readonly=True)]
UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True),
    F("erp_unit_no", "호기", readonly=True, width=90),
    F("unit_name", "호기품명", readonly=True, width=160),
    F("done_rate", "제작 완료율", "rate", readonly=True, width=90),
    F("plan_to", "출하 마일스톤 계획일", "date", readonly=True, width=120),
    F("fc_to", "예상일", "date", readonly=True, width=100),
    F("due_date", "납품예정일", "date", readonly=True, width=100),
    F("due_float", "납기 여유", "int", readonly=True, width=80),
    F("shipped", "출하 여부", "check", readonly=True, width=70),
]


def _sheet(sid: str, label: str, key: list[str], cols, **kw) -> Sheet:
    return Sheet(id=sid, label=label, key=key, columns=cols, editable=False, row_add=False, row_delete=False, **kw)


@screen("02-03")
class SummaryScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN01"
    in_menu = True
    name = "요약정보"
    kind = "처리"
    buttons = ["query"]
    actions = [Action(id="confirm_erp", label="확인", need="rw", scope="doc",
                      ask="ERP에서 받은 차수 변경을 확인했습니다. 일정을 검토하셨습니까?")]
    cond = [PJT_COND]
    jumps = [Jump(id="open_task", label="작업 상세", target="02-07", from_="key_tasks"),
             Jump(id="open_wbs", label="작업", target="02-06", from_="head")]
    head = Head(key=["pjt_seq"], fields=HEAD_FIELDS)
    sheets = [
        _sheet("cards", "STAGE 카드", ["stage_seq"], CARD_COLS, select_query=True),
        _sheet("key_tasks", "STAGE 주요, KEY TASK 현황", ["task_seq"], KEY_COLS, dblclick_jump="open_task"),
        _sheet("task_status", "프로젝트 테스크 진행상태", ["status"], TASK_STATUS_COLS),
        _sheet("issue_by_status", "이슈 현황(상태별)", ["code_cd"], ISSUE_COLS),
        _sheet("issue_by_type", "이슈 현황(구분별)", ["code_cd"], ISSUE_COLS),
        _sheet("units", "호기별 진행", ["unit_seq"], UNIT_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        self.require_project(ctx, pjt_seq, "PJ_VIEW")
        p = project_or_404(s, pjt_seq)
        stage_seq = (key or {}).get("stage_seq") or cond.get("stage_seq")
        kt = key_task_table(s, pjt_seq=pjt_seq, stage_seq=int(stage_seq) if stage_seq else None)
        key_rows = [{**r, "task_info": "상세"} for r in kt["rows"]]
        head = self._head(s, p, kt)
        if ctx.query_from == "cards":  # 카드를 눌러 STAGE를 바꾼 조회: 구역 3만 다시 준다
            return {"head": head, "sheets": {"key_tasks": {"rows": key_rows}}}
        cards = stage_cards(s, pjt_seq=pjt_seq)
        card_rows = [{**c, "gate": " ".join(x for x in (c.get("gate_code"), c.get("gate_name")) if x) or None} for c in cards["cards"]]
        return {"head": head, "sheets": {
            "cards": {"rows": card_rows}, "key_tasks": {"rows": key_rows}, "task_status": {"rows": self._task_status(s, pjt_seq)},
            "issue_by_status": {"rows": self._issues(s, pjt_seq, "by_status")}, "issue_by_type": {"rows": self._issues(s, pjt_seq, "by_type")},
            "units": {"rows": self._units(s, pjt_seq)}}}

    def _head(self, s: Session, p, kt: dict) -> dict:
        tasks = load_tasks(s, p.pjt_seq)
        ch, types = children_map(tasks), type_cds(s)
        root = next((t for t in tasks if t.parent_seq is None), None)
        keys = [t for t in tasks if is_work_leaf(t, ch, types) and code_name(t.task_flag_cd, session=s) in ("주요", "Key")]
        key_done = sum(1 for t in keys if is_done(t))
        key_doing = sum(1 for t in keys if code_name(t.status_cd, session=s) == "진행중")
        cur = next((t for t in tasks if t.task_seq == p.current_stage_task_seq), None)
        stage_name = None
        if cur is not None:
            from ..common import stage_names

            stage_name = stage_names(s).get(cur.stage_seq)
        plan_rate = None
        try:
            from pms.modules.wk import services as wk

            plan_rate = (wk.wk_project_delay_get(s, pjt_seq=p.pjt_seq) or {}).get("base_plan_rate")
        except ImportError:
            pass
        mh_text = "—"
        try:
            from pms.modules.rp import services as rp

            mh = rp.rs_pjt_mh(s, pjt_seq=p.pjt_seq) or {}
            if mh.get("last_recv_at") is not None:
                mh_text = f"{mh.get('mh_total', 0):g} MH" + (" (생산)" if str(mh.get("src_note") or "").startswith("MES") else "")
        except ImportError:
            pass
        units = 0
        try:
            from pms.modules.mf import services as mf

            units = len(mf.list_units(s, pjt_seq=p.pjt_seq) or [])
        except ImportError:
            pass
        ev = s.scalars(select(PjErpEvent).where(PjErpEvent.pjt_seq == p.pjt_seq, PjErpEvent.confirmed_at.is_(None),
                                                PjErpEvent.result_cd == code_of(s, "2015", "반영"),
                                                PjErpEvent.action_cd == code_of(s, "2014", "차수 변경"))
                       .order_by(PjErpEvent.event_seq.desc())).first()
        text = None
        if p.erp_change_pending:
            text = (f"ERP 차수 {ev.erp_rev or p.erp_rev}이 반영되었습니다: {ev.changed_items or '차수'} 변경. 일정을 검토하세요"
                    if ev is not None else f"ERP 차수 {p.erp_rev}이 반영되었습니다. 일정을 검토하세요")
        pm = s.get(SyUser, p.pm_user_seq) if p.pm_user_seq else None
        return {
            "pjt_seq": p.pjt_seq, "erp_change_pending": bool(p.erp_change_pending), "erp_change_text": text, "pjt_name": p.pjt_name,
            "pm_name": pm.user_name if pm else None, "act_mh_text": mh_text, "key_task_text": f"Total {len(keys)} / 완료 {key_done} / 진행중 {key_doing}",
            "member_cnt": s.scalar(select(func.count()).select_from(PjTeam).where(PjTeam.pjt_seq == p.pjt_seq, PjTeam.is_active == True)) or 0,  # noqa: E712
            "plan_period": (f"{root.plan_from or p.erp_plan_from} ~ {root.plan_to or p.erp_plan_to}" if root else f"{p.erp_plan_from} ~ {p.erp_plan_to}"),
            "current_stage": stage_name, "stage_rate": float(cur.done_rate or 0) if cur is not None else None, "erp_pjt_no": p.erp_pjt_no,
            "erp_rev": p.erp_rev, "cust_name": p.cust_name, "unit_cnt": units, "status_cd": p.status_cd, "plan_rate": plan_rate,
            "act_rate": float(root.done_rate) if root is not None and root.done_rate is not None else None,
            "key_stage_name": f"{kt.get('stage_name') or ''} STAGE 주요, KEY TASK 현황".strip()}

    def _task_status(self, s: Session, pjt_seq: int) -> list[dict]:
        tasks = load_tasks(s, pjt_seq)
        ch, types = children_map(tasks), type_cds(s)
        counts: dict[str, int] = defaultdict(int)
        for t in tasks:
            if is_work_leaf(t, ch, types):  # 말단만 센다(요약 행을 세면 부풀기 때문)
                counts[code_name(t.status_cd, session=s) or "미판정"] += 1
        order = ["시작전", "진행중", "지연", "완료"]
        names = order + sorted(n for n in counts if n not in order)
        return [{"status": n, "cnt": counts.get(n, 0)} for n in names if n in order or counts.get(n)]

    def _issues(self, s: Session, pjt_seq: int, part: str) -> list[dict]:
        try:
            from pms.modules.gr import services as gr
        except ImportError:
            return []
        sm = gr.issue_summary(s, pjt_seq=pjt_seq) or {}
        return [{"code_cd": r["code_cd"], "name": r["name"], "cnt": r["count"]} for r in sm.get(part) or []]

    def _units(self, s: Session, pjt_seq: int) -> list[dict]:
        try:
            from pms.modules.mf import services as mf
        except ImportError:
            return []
        fc = {r["unit_seq"]: r for r in unit_forecast(s, pjt_seq=pjt_seq)}
        tasks = load_tasks(s, pjt_seq)
        ch, types = children_map(tasks), type_cds(s)
        by_unit: dict[int, list[WbTask]] = defaultdict(list)
        for t in tasks:
            if t.unit_seq and is_work_leaf(t, ch, types):
                by_unit[t.unit_seq].append(t)
        out = []
        for u in mf.list_units(s, pjt_seq=pjt_seq) or []:
            ts = by_unit.get(u["unit_seq"], [])
            w = sum(t.weight_days or 0 for t in ts)
            rate = (sum(float(t.done_rate or 0) * (t.weight_days or 0) for t in ts) / w) if w else (
                sum(float(t.done_rate or 0) for t in ts) / len(ts) if ts else None)
            f = fc.get(u["unit_seq"], {})
            out.append({"unit_seq": u["unit_seq"], "erp_unit_no": u["erp_unit_no"], "unit_name": u.get("unit_name"),
                        "done_rate": round(rate, 1) if rate is not None else None, "plan_to": f.get("plan_to"), "fc_to": f.get("fc_to"),
                        "due_date": u.get("due_date"), "due_float": f.get("due_float") if f else None, "shipped": bool(u.get("shipped"))})
        return out

    # ---------- Jump ----------
    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """`작업정보` 열: 그 작업의 02-07(읽기 전용 보기 모드)."""
        from ..models import WbTask

        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업을 고르십시오.")
        t = ctx.session.get(WbTask, int(rows[0]["task_seq"]))
        if t is None:
            raise Invalid("작업을 찾을 수 없습니다.")
        self.require_project(ctx, t.pjt_seq, "PJ_VIEW")
        return {"program_id": "02-07", "key": {"task_seq": t.task_seq, "task_key": t.task_key, "mode": "view"}}

    def jump_open_wbs(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("pjt_seq"):
            raise Invalid("프로젝트를 정해야 합니다.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "PJ_VIEW")
        return {"program_id": "02-06", "cond": {"pjt_seq": int(rows[0]["pjt_seq"])}}

    # ---------- 처리 ----------
    def action_confirm_erp(self, ctx: ScreenContext, key, rows, params) -> dict:
        """맨 위 띠의 [확인]: PM이 ERP 차수 변경을 확인했다. 띠가 사라지고(`erp_change_pending` 0) 받은 이력에 확인자·시각이 남고 히스토리 `연동`(경로 화면)에 남는다."""
        s = ctx.session
        pjt_seq = int((key or {}).get("pjt_seq") or 0)
        acc = self.require_project(ctx, pjt_seq, "PJ_VIEW")
        p = project_or_404(s, pjt_seq)
        if "PM" not in acc["roles"] and p.pm_user_seq != ctx.user.user_seq:
            raise Forbidden("ERP 변경은 프로젝트 PM만 확인할 수 있습니다.")
        if not p.erp_change_pending:
            raise Conflict("확인할 ERP 변경이 없습니다.")
        now = clock.now()
        revs = []
        for ev in s.scalars(select(PjErpEvent).where(PjErpEvent.pjt_seq == pjt_seq, PjErpEvent.confirmed_at.is_(None),
                                                      PjErpEvent.action_cd == code_of(s, "2014", "차수 변경"))):
            ev.confirmed_by, ev.confirmed_at = ctx.user.user_seq, now
            revs.append(ev.erp_rev or "")
        p.erp_change_pending = False
        s.flush()
        History(s, pjt_seq, ctx.user.user_seq, "화면").add("연동", "ERP 변경 확인", after=f"차수 {', '.join(r for r in revs if r) or p.erp_rev}")
        return {"message": "ERP 변경을 확인했습니다.", "key": {"pjt_seq": pjt_seq}}


def code_of(s: Session, major: str, name: str) -> str:
    from plant_common.codes import code

    return code(major, name, session=s)
