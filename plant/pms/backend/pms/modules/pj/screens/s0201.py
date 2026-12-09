"""02-01 프로젝트 센터 (설계서 02 5.1절, 8.1·8.2절) — 목록(조회) 화면. 메뉴 `PRJ01`.

- 나오는 프로젝트는 01 `visible_projects`로 거른다(참여·부서 범위·전사 범위, 통제기술은 팀원만, 협력업체는 참여만). 행마다 판정하지 않는다.
- 건수 배지 두 묶음: `시작전 · 진행중 · 지연 · 전체` / `종료 · 홀드`. 앞 묶음의 `전체`는 종료·홀드를 뺀 수다(`active_only` 조건).
  배지의 건수는 상태·`active_only` 조건을 뺀 나머지 조건에 맞는 프로젝트를 센 것이다.
- 보기 방식: 틀로 그릴 수 있는 **목록(표) 보기**를 만든다. 카드 보기·간트 보기는 틀로 못 그리므로 화면 앱이 나중에 그린다 — 같은 조회 응답에
  그 보기에 필요한 값(`fc_finish` 예상 완료일, `unit_done`·`unit_total`, `sec_grade_cd`, `kind_cd`, `status_cd`, 계획기간)을 숨은 열로 싣는다.
- 열 `프로젝트`는 프로젝트명이고 설계서의 "아래 줄 작은 글씨 프로젝트번호"는 `프로젝트번호` 열로 나눴다. `진척`의 위 계획 %·아래 실적 %는 두 열
  (`진척(계획) %`·`진척(실적) %`)이다. 계획 %는 03 `wk_project_delay_get`의 기준선 계획 진척률, 실적 %는 PROJECT 행 완료율이다.
- 행을 누르면(두 번) 그 프로젝트의 요약정보(02-03)로 간다(Jump `{cond: {pjt_seq}}`).
- `프로젝트 등록`(2차)과 `프로그램` 조건(2차)은 만들지 않는다. 사업부 조건의 기본값(상단 막대의 사업부 선택)은 화면 앱에 그 막대가 없어 비워 둔다.
- 엑셀 다운로드는 `PmsScreenApi`가 01 `check_excel_download`를 거쳐 준다(행의 `pjt_seq`).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import Invalid
from plant_common.screen import F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from ...sy.models import SyBizUnit, SyDept
from ...sy.org import dept_tree
from .. import search  # noqa: F401  통합 검색 제공 처리(`@search_provider`)를 등록한다
from ..models import PjTeam, WbTask
from ..services import list_projects

STATUS_RANK = {"지연": 0, "진행중": 1, "시작전": 2, "홀드": 3, "종료": 4}

COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True, width=220),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("party", "구분", readonly=True, width=130),
    F("type_name", "프로젝트유형", readonly=True, width=150),
    F("resp_dept_name", "부서", readonly=True, width=120),
    F("pm_name", "PM", readonly=True, width=80),
    F("current_stage", "현재 단계", readonly=True, width=90),
    F("plan_from", "시작일", "date", readonly=True, width=100),
    F("plan_to", "종료일", "date", readonly=True, width=100),
    F("status_cd", "상태", "code", major="2001", readonly=True, width=70),
    F("plan_rate", "진척(계획) %", "rate", readonly=True, width=90),
    F("act_rate", "진척(실적) %", "rate", readonly=True, width=90),
    F("unit_text", "호기", readonly=True, width=60),
    F("due_date", "납기일", "date", readonly=True, width=100),
    F("issue_cnt", "이슈", "int", readonly=True, width=60),
    F("deliv_cnt", "산출물", "int", readonly=True, width=60),
    # 카드·간트 보기용(화면 앱이 나중에 그린다)
    F("kind_cd", "구분 코드", "code", major="2003", readonly=True, hidden=True),
    F("fc_finish", "예상 완료일", "date", readonly=True, hidden=True),
    F("unit_done", "출하 호기 수", "int", readonly=True, hidden=True),
    F("unit_total", "전체 호기 수", "int", readonly=True, hidden=True),
    F("sec_grade_cd", "등급", "code", major="1008", readonly=True, hidden=True),
    F("pm_user_seq", "PM 키", "int", readonly=True, hidden=True),
]


@screen("02-01")
class ProjectCenterScreen(PmsScreen):
    module = "pj"
    menu_cd = "PRJ01"
    in_menu = True
    name = "프로젝트 센터"
    kind = "조회"
    buttons = ["query"]
    badges = [
        Badge("ready", "시작전", {"status_cd": "@code:2001:시작전", "active_only": False}),
        Badge("doing", "진행중", {"status_cd": "@code:2001:진행중", "active_only": False}),
        Badge("late", "지연", {"status_cd": "@code:2001:지연", "active_only": False}),
        Badge("all", "전체", {"status_cd": None, "active_only": True}),
        Badge("done", "종료", {"status_cd": "@code:2001:종료", "active_only": False}),
        Badge("hold", "홀드", {"status_cd": "@code:2001:홀드", "active_only": False}),
    ]
    cond = [
        F("biz_unit_seq", "사업부", "help", help="biz_unit"),
        F("resp_dept_seq", "수행부서", "help", help="dept"),
        F("include_sub", "하위 포함", "check", default=True),
        F("pm_user_seq", "PM", "help", help="user"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("kind_cd", "구분", "code", major="2003"),
        F("period_from", "기간", "date"),
        F("period_to", "기간", "date"),
        F("mine", "내 프로젝트만", "check"),
    ]
    cond_more = [F("status_cd", "상태", "code", major="2001"), F("active_only", "종료·홀드 제외", "check", default=True)]
    jumps = [Jump(id="open_summary", label="요약정보", target="02-03", from_="sheet1"),
             Jump(id="open_wbs", label="작업", target="02-06", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="프로젝트", key=["pjt_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open_summary")]

    # ---------- 조회 ----------
    def _rows(self, s: Session, user_seq: int, cond: dict) -> list[dict]:
        biz_cd = None
        if cond.get("biz_unit_seq"):
            bu = s.get(SyBizUnit, int(cond["biz_unit_seq"]))
            biz_cd = bu.biz_unit_cd if bu else "\0"  # 없는 사업부면 아무것도 맞지 않게
        found = list_projects(s, user=user_seq, biz_unit_cd=biz_cd)
        if cond.get("resp_dept_seq"):
            depts = dept_tree(s, int(cond["resp_dept_seq"])) if cond.get("include_sub") else {int(cond["resp_dept_seq"])}
            found = [r for r in found if r["resp_dept_seq"] in depts]
        if cond.get("pm_user_seq"):
            found = [r for r in found if r["pm_user_seq"] == int(cond["pm_user_seq"])]
        if cond.get("type_seq"):
            found = [r for r in found if r["type_seq"] == int(cond["type_seq"])]
        if cond.get("kind_cd"):
            found = [r for r in found if r["kind_cd"] == cond["kind_cd"]]
        pf, pt = cond.get("period_from"), cond.get("period_to")
        if pf or pt:  # 계획기간이 겹치는 프로젝트
            def overlaps(r: dict) -> bool:
                a, b = r["plan_from"], r["plan_to"]
                if a is None and b is None:
                    return False
                return (pt is None or a is None or a <= pt) and (pf is None or b is None or b >= pf)

            found = [r for r in found if overlaps(r)]
        if cond.get("mine"):
            mine = set(s.scalars(select(PjTeam.pjt_seq).where(PjTeam.user_seq == user_seq, PjTeam.is_active == True)))  # noqa: E712
            found = [r for r in found if r["pjt_seq"] in mine]
        return found

    def _decorate(self, s: Session, found: list[dict]) -> list[dict]:
        ids = [r["pjt_seq"] for r in found]
        if not ids:
            return []
        roots = {t.pjt_seq: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq.in_(ids), WbTask.parent_seq.is_(None)))}
        dept_names = {d.dept_seq: d.dept_name for d in s.scalars(select(SyDept).where(SyDept.dept_seq.in_({r["resp_dept_seq"] for r in found if r["resp_dept_seq"]})))}
        units: dict[int, list[dict]] = defaultdict(list)
        issues: dict[int, int] = {}
        plan_rate: dict[int, float | None] = {}
        try:
            from pms.modules.mf import services as mf

            for u in mf.list_units(s, pjt_seqs=ids) or []:
                units[u["pjt_seq"]].append(u)
        except ImportError:
            pass
        try:
            from pms.modules.gr import services as gr

            for pid in ids:
                issues[pid] = int((gr.issue_summary(s, pjt_seq=pid) or {}).get("open_count") or 0)
        except ImportError:
            pass
        try:
            from pms.modules.wk import services as wk

            for pid in ids:
                plan_rate[pid] = (wk.wk_project_delay_get(s, pjt_seq=pid) or {}).get("base_plan_rate")
        except ImportError:
            pass
        docs: dict[int, int] = {}
        try:
            from sqlalchemy import func

            from pms.modules.gr.models import DvDoc

            docs = {pid: n for pid, n in s.execute(select(DvDoc.pjt_seq, func.count()).where(DvDoc.pjt_seq.in_(ids), DvDoc.is_deleted == False)  # noqa: E712
                                                    .group_by(DvDoc.pjt_seq))}
        except ImportError:
            pass
        out = []
        for r in found:
            us = units.get(r["pjt_seq"], [])
            open_due = [u["due_date"] for u in us if not u.get("shipped") and u.get("due_date")]
            kind = code_name(r["kind_cd"], session=s)
            party = "자체 투자" if kind == "자체 투자" else ("해외 발주처" if kind == "해외 수주" else (r["cust_name"] or ""))
            root = roots.get(r["pjt_seq"])
            out.append({
                "pjt_seq": r["pjt_seq"], "pjt_name": r["pjt_name"], "pjt_no": r["erp_pjt_no"], "party": party, "type_name": r["type_name"],
                "resp_dept_name": dept_names.get(r["resp_dept_seq"]) or r["resp_dept_cd"], "pm_name": r["pm_name"], "current_stage": r["current_stage"],
                "plan_from": r["plan_from"], "plan_to": r["plan_to"], "status_cd": r["status_cd"],
                "plan_rate": plan_rate.get(r["pjt_seq"]), "act_rate": float(root.done_rate) if root and root.done_rate is not None else None,
                "unit_text": f"{sum(1 for u in us if u.get('shipped'))}/{len(us)}" if us else "", "due_date": min(open_due) if open_due else None,
                "issue_cnt": issues.get(r["pjt_seq"], 0), "deliv_cnt": docs.get(r["pjt_seq"], 0), "kind_cd": r["kind_cd"],
                "fc_finish": r["fc_finish"], "unit_done": sum(1 for u in us if u.get("shipped")), "unit_total": len(us),
                "sec_grade_cd": r["sec_grade_cd"], "pm_user_seq": r["pm_user_seq"]})
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        found = self._rows(s, ctx.user.user_seq, cond)
        rows = self._decorate(s, found)
        names = {r["pjt_seq"]: code_name(r["status_cd"], session=s) for r in rows}
        counts = {"ready": 0, "doing": 0, "late": 0, "all": 0, "done": 0, "hold": 0}
        for st in names.values():  # 상태·active_only를 뺀 나머지 조건에 맞는 프로젝트
            if st in ("시작전", "진행중", "지연"):
                counts["all"] += 1
            counts[{"시작전": "ready", "진행중": "doing", "지연": "late", "종료": "done", "홀드": "hold"}[st]] += 1
        if cond.get("status_cd"):
            rows = [r for r in rows if r["status_cd"] == cond["status_cd"]]
        if cond.get("active_only"):
            rows = [r for r in rows if names[r["pjt_seq"]] not in ("종료", "홀드")]
        rows.sort(key=lambda r: (STATUS_RANK.get(names[r["pjt_seq"]], 9), r["due_date"] is None, r["due_date"] or date.max, r["pjt_seq"]))
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": counts}

    def jump_open_summary(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("열 프로젝트를 고르십시오.")
        return {"cond": {"pjt_seq": int(rows[0]["pjt_seq"])}}

    def jump_open_wbs(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """프로젝트 센터에서 작업(02-06)으로 간다(진행 중인 호기·작업을 바로 보려고)."""
        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("열 프로젝트를 고르십시오.")
        return {"program_id": "02-06", "cond": {"pjt_seq": int(rows[0]["pjt_seq"])}}
