"""02-04 기본정보 (설계서 02 5.2절, 7.15절, 8.2절) — 프로젝트 안 화면. 메뉴 `PIN02`(협력업체는 못 연다).

ERP에서 온 칸은 회색(`readonly`)이고 서버도 요청 값을 믿지 않는다(연동 계약 1절 원칙 2). 저장하는 칸은 PMS 칸뿐이다:
`주요 여부`, `PMO`, `자동일정`, `등급`·`출처`(높이는 것만), `제품기능(설명)`, `비고`. 첨부는 04 `file_put`·`file_list`·`file_remove`를 처리 버튼과 시트로 쓴다.

탭: 프로젝트 정보(머리) / 게이트(맨 위 게이트 띠: 04 게이트 상태, 계획완료 ~ 예상완료) / 호기·납품품목(05, 읽기) / ERP 수신 이력(`pj_erp_event`) / 첨부파일.

규칙(5.2절): 1 저장은 `can(…, PJ_EDIT)`(PM, PMO). 2 PMO는 PM과 같은 사람일 수 없다(PM이 ERP에서 바뀌어 같아지면 PMO 칸을 비우고 `PJ-PMO-CLEARED`는 수신 쪽이 한다).
3 PMO 칸을 저장하면 팀 구성에 역할 `PMO`가 들어가고 앞 PMO는 빠진다(감사 `프로젝트역할변경`, 새 PMO에게 `PJ-TEAM-ADD`). 4 자체 투자 프로젝트의 [홀드]·[홀드 해제]·[종료]는 PM만,
[종료]는 ERP 완료와 같은 점검을 하고 걸리면 막는다(ERP 프로젝트는 ERP 완료/중단처리로만 바뀐다). 5 바뀐 칸은 히스토리 `프로젝트 정보`로 남는다.
종료된 프로젝트는 고칠 수 없고(4.2절), 홀드 프로젝트는 PMS 칸을 고칠 수 있다.

첨부 올리기는 틀에 파일 입력 칸이 없어 처리 버튼의 입력 창에 파일 이름과 base64 내용을 넣는 방식이다(12절). 내려받기는 04의 파일 화면이 맡는다.
"""

from __future__ import annotations

import base64
import binascii

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ...sy.models import SyBizUnit, SyDept, SyUser
from ...sy.services import audit, grade_level, nt_put
from .. import team as tm
from ..erp_sync import close_project, completion_check, set_mgmt_status
from ..history import History
from ..inner import PJT_COND, need_project, project_or_404
from ..models import PjErpEvent, PjProject, PjType, WbTask, WbTemplate
from ..services import stage_cards

OPTS_MAJOR = [{"value": 1, "label": "주요함"}, {"value": 0, "label": "주요하지 않음"}]
OPTS_AUTO = [{"value": 0, "label": "미사용"}, {"value": 1, "label": "사용"}]

HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("mgmt_status_text", "관리 상태", readonly=True),
    F("state_notice", "상태 안내", readonly=True),
    F("kind_cd", "구분", "code", major="2003", readonly=True),
    F("is_major", "주요 여부", "select", options=OPTS_MAJOR),
    F("erp_pjt_no", "프로젝트 번호", readonly=True),
    F("erp_rev", "차수", readonly=True),
    F("pjt_name", "프로젝트 명", readonly=True),
    F("type_name", "프로젝트유형", readonly=True),
    F("cust_name", "매출처", readonly=True),
    F("biz_unit_name", "사업부", readonly=True),
    F("resp_dept_name", "책임부서", readonly=True),
    F("resp_user_name", "책임자", readonly=True),
    F("pm_name", "프로젝트 관리자", readonly=True),
    F("pmo_user_seq", "PMO", "help", help="user"),
    F("pmo_dept_name", "PMO 부서", readonly=True),
    F("erp_plan_from", "계획기간", "date", readonly=True),
    F("erp_plan_to", "계획기간 종료", "date", readonly=True),
    F("contract_from", "계약기간", "date", readonly=True),
    F("contract_to", "계약기간 종료", "date", readonly=True),
    F("wbs_plan_from", "WBS 일정", "date", readonly=True),
    F("wbs_plan_to", "WBS 일정 종료", "date", readonly=True),
    F("tmpl_name", "WBS 템플릿", readonly=True),
    F("auto_schedule_yn", "자동일정", "select", options=OPTS_AUTO),
    F("sec_grade_cd", "등급", "code", major="1008"),
    F("data_origin_cd", "출처", "code", major="1009"),
    F("description", "제품기능(설명)", "textarea"),
    F("note", "비고", "textarea"),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
GATE_COLS = [
    F("gate", "게이트", readonly=True, width=170),
    F("plan_to", "계획완료", "date", readonly=True, width=100),
    F("fc_to", "예상완료", "date", readonly=True, width=100),
    F("gate_status", "게이트 상태", readonly=True, width=90),
]
UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True),
    F("erp_unit_no", "호기번호", readonly=True, width=100),
    F("unit_name", "호기품명", readonly=True, width=160),
    F("due_date", "납품예정일", "date", readonly=True, width=100),
    F("shipped", "납품여부", "check", readonly=True, width=70),
]
EVENT_COLS = [
    F("event_seq", "이력", "int", hidden=True),
    F("recv_at", "받은 일시", "datetime", readonly=True, width=140),
    F("action_cd", "동작", "code", major="2014", readonly=True, width=80),
    F("erp_rev", "차수", readonly=True, width=50),
    F("result_cd", "결과", "code", major="2015", readonly=True, width=60),
    F("reject_text", "거부 사유", readonly=True, width=300),
]
FILE_COLS = [
    F("file_seq", "파일", "int", hidden=True),
    F("file_name", "파일명", readonly=True, width=240),
    F("ver_no", "버전", "int", readonly=True, width=60),
    F("uploaded_by_name", "등록자", readonly=True, width=90),
    F("uploaded_at", "등록일", "datetime", readonly=True, width=140),
]
INFO_FIELDS = [f.name for f in HEAD_FIELDS if not f.hidden]


def _sheet(sid: str, label: str, key: str, cols) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False)


def _flag(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "yes")


def _rank(major: str, cd: str | None, s: Session) -> int:
    if not cd:
        return 0
    return grade_level(cd, session=s) if major == "1008" else int(cd[-3:])


@screen("02-04")
class BasicInfoScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN02"
    in_menu = True
    name = "기본정보"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [PJT_COND]
    head = Head(key=["pjt_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="info", label="프로젝트 정보", blocks=[], head_fields=INFO_FIELDS),
        Tab(id="gates", label="게이트", blocks=["gates"]),
        Tab(id="units", label="호기·납품품목", blocks=["units"]),
        Tab(id="events", label="ERP 수신 이력", blocks=["events"]),
        Tab(id="files", label="첨부파일", blocks=["files"]),
    ]
    sheets = [_sheet("gates", "게이트", "gate", GATE_COLS), _sheet("units", "호기·납품품목", "unit_seq", UNIT_COLS),
              _sheet("events", "ERP 수신 이력", "event_seq", EVENT_COLS), _sheet("files", "첨부파일", "file_seq", FILE_COLS)]
    actions = [
        Action(id="add_file", label="첨부 올리기", need="rw", scope="doc",
               params=[F("file_name", "파일명", required=True), F("content_b64", "파일 내용(base64)", "textarea", required=True),
                       F("ver_memo", "메모")]),
        Action(id="remove_file", label="첨부 삭제", need="rw", scope="rows", ask="선택한 첨부를 삭제합니다. 계속하시겠습니까?"),
        Action(id="hold", label="홀드", need="rw", scope="doc", ask="자체 투자 프로젝트를 홀드합니다. 계속하시겠습니까?"),
        Action(id="unhold", label="홀드 해제", need="rw", scope="doc"),
        Action(id="finish", label="종료", need="rw", scope="doc", ask="자체 투자 프로젝트를 종료합니다. 종료하면 고칠 수 없습니다. 계속하시겠습니까?"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int((key or {}).get("pjt_seq") or cond["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW")
        p = project_or_404(s, pjt_seq)
        return {"head": self._head(s, p), "sheets": {
            "gates": {"rows": self._gates(s, pjt_seq)}, "units": {"rows": self._units(s, pjt_seq)},
            "events": {"rows": self._events(s, pjt_seq)}, "files": {"rows": self._files(s, pjt_seq)}}}

    def _head(self, s: Session, p: PjProject) -> dict:
        names = {u.user_seq: u for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({x for x in (p.pm_user_seq, p.pmo_user_seq, p.resp_user_seq) if x})))}
        dept = s.get(SyDept, p.resp_dept_seq) if p.resp_dept_seq else None
        bu = s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == p.biz_unit_cd)).first() if p.biz_unit_cd else None
        pmo = names.get(p.pmo_user_seq)
        pmo_dept = s.get(SyDept, pmo.dept_seq) if pmo and pmo.dept_seq else None
        root = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).first()
        tmpl = s.get(WbTemplate, p.tmpl_seq) if p.tmpl_seq else None
        kind = code_name(p.kind_cd, session=s)
        mgmt = code_name(p.mgmt_status_cd, session=s)
        head = {
            "pjt_seq": p.pjt_seq, "mgmt_status_text": f"* 현재 상태는 {mgmt} 상태 입니다.",
            "state_notice": None if kind == "자체 투자" else "상태는 ERP 완료/중단처리로 바뀝니다.", "kind_cd": p.kind_cd, "is_major": 1 if p.is_major else 0,
            "erp_pjt_no": p.erp_pjt_no, "erp_rev": p.erp_rev, "pjt_name": p.pjt_name,
            "type_name": s.get(PjType, p.type_seq).type_name if p.type_seq else None, "cust_name": p.cust_name,
            "biz_unit_name": bu.biz_unit_name if bu else None, "resp_dept_name": dept.dept_name if dept else p.resp_dept_cd,
            "resp_user_name": names[p.resp_user_seq].user_name if p.resp_user_seq in names else p.resp_emp_no,
            "pm_name": names[p.pm_user_seq].user_name if p.pm_user_seq in names else p.pm_emp_no, "pmo_user_seq": p.pmo_user_seq,
            "pmo_dept_name": pmo_dept.dept_name if pmo_dept else None, "erp_plan_from": p.erp_plan_from, "erp_plan_to": p.erp_plan_to,
            "contract_from": p.contract_from, "contract_to": p.contract_to, "wbs_plan_from": root.plan_from if root else None,
            "wbs_plan_to": root.plan_to if root else None, "tmpl_name": f"{tmpl.tmpl_name} v{p.tmpl_ver or tmpl.ver}" if tmpl else None,
            "auto_schedule_yn": 1 if p.auto_schedule_yn else 0, "sec_grade_cd": p.sec_grade_cd, "data_origin_cd": p.data_origin_cd,
            "description": p.description, "note": p.note, "updated_at": p.updated_at}
        fill_help(s, [head], "pmo_user_seq", "user")
        return head

    def _gates(self, s: Session, pjt_seq: int) -> list[dict]:
        return [{"gate": " ".join(x for x in (c.get("gate_code"), c.get("gate_name")) if x), "plan_to": c.get("plan_to"), "fc_to": c.get("fc_to"),
                 "gate_status": c.get("gate_status")} for c in stage_cards(s, pjt_seq=pjt_seq)["cards"]]

    def _units(self, s: Session, pjt_seq: int) -> list[dict]:
        try:
            from pms.modules.mf import services as mf
        except ImportError:
            return []
        return [{"unit_seq": u["unit_seq"], "erp_unit_no": u["erp_unit_no"], "unit_name": u.get("unit_name"), "due_date": u.get("due_date"),
                 "shipped": bool(u.get("shipped"))} for u in mf.list_units(s, pjt_seq=pjt_seq) or []]

    def _events(self, s: Session, pjt_seq: int) -> list[dict]:
        return [{c.name: getattr(e, c.name, None) for c in EVENT_COLS} for e in s.scalars(
            select(PjErpEvent).where(PjErpEvent.pjt_seq == pjt_seq).order_by(PjErpEvent.recv_at.desc(), PjErpEvent.event_seq.desc()))]

    def _files(self, s: Session, pjt_seq: int) -> list[dict]:
        try:
            from pms.modules.gr import services as gr
        except ImportError:
            return []
        return [{c.name: f.get(c.name) for c in FILE_COLS} for f in gr.file_list(s, owner_kind="프로젝트", owner_key=pjt_seq)]

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        pjt_seq = int((head or {}).get("pjt_seq") or 0)
        need_project(ctx, pjt_seq, "PJ_EDIT")  # 규칙 1: PM, PMO
        p = project_or_404(s, pjt_seq)
        if code_name(p.mgmt_status_cd, session=s) == "종료":
            raise Conflict("종료된 프로젝트는 고칠 수 없습니다.")
        check_updated_at(p, head.get("updated_at"))
        errs = Errors()
        h = History(s, pjt_seq, ctx.user.user_seq, "화면")
        changes: list[tuple[str, object, object]] = []

        def put(label: str, attr: str, new):
            old = getattr(p, attr)
            if old != new:
                changes.append((label, old, new))
                setattr(p, attr, new)

        if "is_major" in head:
            put("주요 여부", "is_major", _flag(head["is_major"]))
        if "auto_schedule_yn" in head:
            put("자동일정", "auto_schedule_yn", _flag(head["auto_schedule_yn"]))
        for field, label, major in (("sec_grade_cd", "등급", "1008"), ("data_origin_cd", "출처", "1009")):
            new = head.get(field)
            if new and new != getattr(p, field):
                if _rank(major, new, s) < _rank(major, getattr(p, field), s):  # 연동 계약 3절: 낮출 수 없고 높이는 것만
                    errs.add("head", None, field, f"{label}은(는) 낮출 수 없습니다. 높이는 것만 됩니다.")
                else:
                    h.add("프로젝트 정보", label, before=code_name(getattr(p, field), session=s), after=code_name(new, session=s))
                    setattr(p, field, new)
        for field, label in (("description", "제품기능(설명)"), ("note", "비고")):
            if field in head:
                put(label, field, (head[field] or None))
        pmo_note = None
        if "pmo_user_seq" in head:
            new_pmo = head.get("pmo_user_seq") or None
            if new_pmo != p.pmo_user_seq:
                self._check_pmo(s, p, new_pmo, errs)
                errs.raise_if_any()
                pmo_note = self._set_pmo(s, p, new_pmo, h, ctx)
        errs.raise_if_any()
        for label, old, new in changes:
            h.add("프로젝트 정보", label, before=old, after=new)
        s.flush()
        return {"key": {"pjt_seq": pjt_seq}, "message": "저장했습니다." + (f" {pmo_note}" if pmo_note else "")}

    def _check_pmo(self, s: Session, p: PjProject, new_pmo: int | None, errs: Errors) -> None:
        if new_pmo is None:
            return
        if new_pmo == p.pm_user_seq:  # 규칙 2
            errs.add("head", None, "pmo_user_seq", "PM과 같은 사람은 PMO로 지정할 수 없습니다.")
            return
        u = s.get(SyUser, new_pmo)
        if u is None or u.is_deleted:
            errs.add("head", None, "pmo_user_seq", "없는 사용자입니다.")
        elif code_name(u.user_kind_cd, session=s) == "협력업체":
            errs.add("head", None, "pmo_user_seq", "협력업체 사용자는 PMO가 될 수 없습니다(역할은 협력업체만 받습니다).")
        elif u.emp_status_cd != code("1001", "재직", session=s) or u.acct_status_cd != code("1006", "사용", session=s):
            errs.add("head", None, "pmo_user_seq", "재직 중이고 계정을 쓸 수 있는 사람만 PMO로 지정할 수 있습니다.")

    def _set_pmo(self, s: Session, p: PjProject, new_pmo: int | None, h: History, ctx: ScreenContext) -> str:
        """규칙 3: 팀 구성에 역할 `PMO`를 넣고 앞 PMO는 뺀다. 감사 `프로젝트역할변경`, 새 PMO에게 `PJ-TEAM-ADD`."""
        old = p.pmo_user_seq
        label = lambda uid: (lambda u: f"{u.user_name}({u.emp_no or u.login_id})" if u else None)(s.get(SyUser, uid) if uid else None)  # noqa: E731
        if old:
            om = tm.member_of(s, p.pjt_seq, old)
            if om is not None:
                tm.drop_role(s, om, "PMO")
                tm.drop_member_if_empty(s, om)
        p.pmo_user_seq = new_pmo
        h.add("프로젝트 정보", "PMO", before=label(old), after=label(new_pmo))
        h.add("팀 구성", "역할", before=f"{label(old)}: PMO" if old else None, after=f"{label(new_pmo)}: PMO" if new_pmo else None)
        note = None
        if new_pmo:
            m = tm.ensure_member(s, p.pjt_seq, new_pmo, "화면")
            added = tm.add_role(s, m, "PMO")
            if added:
                nt_put("PJ-TEAM-ADD", [new_pmo], {"pjt_seq": p.pjt_seq, "ref_table": "pj_team", "ref_seq": m.team_seq},
                       {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "actor_name": ctx.user.user_name or ctx.user.user_id, "roles": "PMO",
                        "pjt_seq": p.pjt_seq}, dedup_key=f"{p.pjt_seq}:{new_pmo}:PMO", session=s)
            note = f"PMO를 {label(new_pmo)}(으)로 지정했습니다."
        else:
            note = "PMO 지정을 비웠습니다."
        audit("프로젝트역할변경", "pj_project", p.pjt_seq, f"{p.erp_pjt_no} PMO", {"pmo": label(old)}, {"pmo": label(new_pmo)}, pjt_seq=p.pjt_seq, session=s)
        s.flush()
        return note

    # ---------- 첨부 ----------
    def action_add_file(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        pjt_seq = int((key or {}).get("pjt_seq") or 0)
        need_project(ctx, pjt_seq, "PJ_EDIT")
        p = project_or_404(s, pjt_seq)
        if code_name(p.mgmt_status_cd, session=s) == "종료":
            raise Conflict("종료된 프로젝트는 고칠 수 없습니다.")
        try:
            data = base64.b64decode(params["content_b64"], validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 내용이 base64 글이 아닙니다.") from None
        from pms.modules.gr import services as gr

        out = gr.file_put(s, owner_kind="프로젝트", owner_key=pjt_seq, file_name=params["file_name"], data=data, pjt_seq=pjt_seq,
                          user_seq=ctx.user.user_seq, sec_grade=p.sec_grade_cd, data_origin=p.data_origin_cd, ver_memo=params.get("ver_memo") or None)
        History(s, pjt_seq, ctx.user.user_seq, "화면").add("프로젝트 정보", "첨부 추가", after=out["file_name"])
        return {"message": f"'{out['file_name']}'을(를) 올렸습니다.", "key": {"pjt_seq": pjt_seq}}

    def action_remove_file(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        pjt_seq = int((key or {}).get("pjt_seq") or 0)
        need_project(ctx, pjt_seq, "PJ_EDIT")
        p = project_or_404(s, pjt_seq)
        if code_name(p.mgmt_status_cd, session=s) == "종료":
            raise Conflict("종료된 프로젝트는 고칠 수 없습니다.")
        from pms.modules.gr import services as gr

        mine = {f["file_seq"]: f for f in gr.file_list(s, owner_kind="프로젝트", owner_key=pjt_seq)}
        ids = [int(r["file_seq"]) for r in rows if r.get("file_seq") is not None]
        if not ids:
            raise Invalid("삭제할 파일을 고르십시오.")
        for fid in ids:
            if fid not in mine:
                raise NotFound("이 프로젝트의 첨부가 아닙니다.")
        h = History(s, pjt_seq, ctx.user.user_seq, "화면")
        for fid in ids:
            gr.file_remove(s, file_seq=fid, user_seq=ctx.user.user_seq)
            h.add("프로젝트 정보", "첨부 삭제", before=mine[fid]["file_name"])
        return {"message": f"첨부 {len(ids)}건을 삭제했습니다.", "key": {"pjt_seq": pjt_seq}}

    # ---------- 자체 투자의 홀드·홀드 해제·종료 (규칙 4) ----------
    def _own_project(self, ctx: ScreenContext, key) -> PjProject:
        s = ctx.session
        pjt_seq = int((key or {}).get("pjt_seq") or 0)
        acc = need_project(ctx, pjt_seq, "PJ_VIEW")
        p = project_or_404(s, pjt_seq)
        if code_name(p.kind_cd, session=s) != "자체 투자":
            raise Conflict("ERP 프로젝트의 상태는 ERP 완료/중단처리로 바뀝니다. 이 버튼은 자체 투자 프로젝트에만 씁니다.")
        if "PM" not in acc["roles"] and p.pm_user_seq != ctx.user.user_seq:
            raise Forbidden("자체 투자 프로젝트의 홀드·종료는 프로젝트 PM만 할 수 있습니다.")
        return p

    def action_hold(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        p = self._own_project(ctx, key)
        if code_name(p.mgmt_status_cd, session=s) != "진행":
            raise Conflict("진행 중인 프로젝트만 홀드할 수 있습니다.")
        set_mgmt_status(s, p, "홀드", reason="직접 변경", by_user_seq=ctx.user.user_seq)
        return {"message": "홀드했습니다.", "key": {"pjt_seq": p.pjt_seq}}

    def action_unhold(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        p = self._own_project(ctx, key)
        if code_name(p.mgmt_status_cd, session=s) != "홀드":
            raise Conflict("홀드된 프로젝트만 홀드를 풀 수 있습니다.")
        set_mgmt_status(s, p, "진행", reason="직접 변경", by_user_seq=ctx.user.user_seq)
        return {"message": "홀드를 풀었습니다.", "key": {"pjt_seq": p.pjt_seq}}

    def action_finish(self, ctx: ScreenContext, key, rows, params) -> dict:
        """ERP 완료와 같은 점검(`completion_check`). 거부 사유가 있으면 막고 사유를 보인다. 경고(열린 작업·이슈)는 알리고 받아들인다."""
        s = ctx.session
        p = self._own_project(ctx, key)
        if code_name(p.mgmt_status_cd, session=s) == "종료":
            raise Conflict("이미 종료된 프로젝트입니다.")
        rejects, warns = completion_check(s, p.pjt_seq)
        if rejects:
            raise Conflict("종료할 수 없습니다: " + "; ".join(f"{r['message']} [{r['code']}]" for r in rejects), code="completion_rejected")
        close_project(s, p, reason="직접 변경", by_user_seq=ctx.user.user_seq)
        return {"message": "종료했습니다." + ("".join(f" ({w['message']})" for w in warns)), "key": {"pjt_seq": p.pjt_seq}}
