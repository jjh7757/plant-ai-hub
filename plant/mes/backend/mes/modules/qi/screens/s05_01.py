"""05-01 ITP템플릿등록 (MES 05 5.9절, 6.2절 `qi_itp_tpl`·`qi_itp_tpl_act`, 7.1절, 8.1~8.2절).

- 처리 화면(seed 종류). 왼쪽 시트 `tpls` = 템플릿 개정 목록, 오른쪽 = 머리(개정 한 건) + 시트 `acts`(활동 행). 규칙은 `tpl_services`(머리말 표)가 지킨다.
- 개정 흐름: 작성 → [검토 요청] → 검토 → [승인] → 유효, [개정]으로 새 Rev. 유효·검토 중인 개정은 고칠 수 없다(409). 승인·반려·폐지는 `QI.ITP.APPROVE`(작성자 아님),
  저장·개정·검토 요청·복사·기본값 채우기는 `QI.ITP.EDIT`.
- 머리의 `작성·검토·승인자·일` 중 검토자는 6.2절 테이블에 칸이 없어 작성자(`created_by`)와 승인자·승인일만 보인다(12절).
- 조회조건 `개정상태`는 개정상태 코드 `1510`(작성·검토·승인·유효·폐지)이다(5.9절은 01 `1510`이라 적었다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...sy.services import code
from .. import tpl_services as ts
from ..models import QiItpTpl
from ._common import require_func, truth, user_labels

PID = "05-01"

HEAD_FIELDS = [
    F("tpl_seq", "템플릿", "int", hidden=True),
    F("tpl_cd", "템플릿코드", required=True, key_edit=True),
    F("tpl_name", "템플릿명", required=True, width=3),
    F("routing_cds", "공정흐름유형", required=True, width=2),
    F("code_basis", "적용 코드·사양", width=3),
    F("rev_no", "Rev", "int", readonly=True),
    F("rev_status", "개정상태", "code", major="1510", readonly=True),
    F("change_note", "바뀐 점", "textarea", width=4),
    F("created_by_nm", "작성자", readonly=True),
    F("approved_by_nm", "승인자", readonly=True),
    F("approved_at", "승인일시", "datetime", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
TPL_COLS = [
    F("tpl_seq", "템플릿", "int", hidden=True),
    F("tpl_cd", "템플릿코드", readonly=True, width=110),
    F("tpl_name", "템플릿명", readonly=True, width=150),
    F("rev_no", "Rev", "int", readonly=True, width=45),
    F("rev_status", "개정상태", "code", major="1510", readonly=True, width=70),
    F("routing_cds", "공정흐름유형", readonly=True, width=100),
]
ACT_COLS = [
    F("tpl_act_seq", "활동", "int", hidden=True),
    F("sort_no", "순서", "int", required=True, width=55),
    F("act_name", "활동 이름", required=True, width=160),
    F("act_kind", "활동종류", "code", major="5503", required=True, width=100),
    F("proc_cd", "공정", width=65),
    F("insp_item_seq", "검사항목", "help", help="qi_insp_item", width=130),
    F("std_ref", "기준·절차서", width=130),
    F("accept_text", "합격 기준", width=160),
    F("hydro_factor", "수압 계수", "price", width=70),
    F("hold_min", "최소 유지(분)", "int", width=80),
    F("record_form", "기록 양식", width=110),
    F("block_target", "막는대상", "code", major="5504", required=True, width=100),
    F("pt_self", "자체", "code", major="5502", width=60),
    F("pt_ai", "공인검사원", "code", major="5502", width=80),
    F("pt_owner", "발주처", "code", major="5502", width=60),
    F("remark", "비고", width=120),
]
ACT_NAMES = [c.name for c in ACT_COLS if c.name != "tpl_act_seq"]
ACT_LABELS = [c.label for c in ACT_COLS if not c.hidden]


@screen(PID)
class TplScreen(Screen):
    module = "qi"
    name = "ITP템플릿등록"
    kind = "처리"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        F("tpl_cd", "템플릿코드"),
        F("routing_cd", "공정흐름유형"),
        F("rev_status", "개정상태", "code", major="1510"),
        F("valid_only", "유효만", "check"),
    ]
    layout = Layout(left=["tpls"], left_width=470)
    head = Head(key=["tpl_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="acts", label="활동", blocks=["acts"])]
    sheets = [
        Sheet(id="tpls", label="템플릿", key=["tpl_seq"], columns=TPL_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="acts", label="활동", key=["tpl_act_seq"], columns=ACT_COLS),
    ]
    actions = [
        Action(id="revise", label="개정", scope="doc", action_cd=ts.EDIT_FUNC, params=[F("change_note", "바뀐 점", "textarea", required=True)]),
        Action(id="submit", label="검토 요청", scope="doc", action_cd=ts.EDIT_FUNC, ask="검토를 요청하시겠습니까? 요청하면 고칠 수 없습니다."),
        Action(id="approve", label="승인", scope="doc", action_cd=ts.APPROVE_FUNC, ask="이 개정을 승인하시겠습니까? 승인하면 유효가 되고 앞 Rev는 폐지됩니다."),
        Action(id="reject", label="반려", scope="doc", action_cd=ts.APPROVE_FUNC, ask="이 개정을 반려하시겠습니까?"),
        Action(id="obsolete", label="폐지", scope="doc", action_cd=ts.APPROVE_FUNC, ask="템플릿의 모든 개정이 폐지됩니다. 계속할까요?"),
        Action(id="copy", label="복사", scope="doc", action_cd=ts.EDIT_FUNC, params=[F("new_cd", "새 템플릿코드", required=True), F("new_name", "새 템플릿명")]),
        Action(id="fill_default", label="기본값 채우기", scope="doc", action_cd=ts.EDIT_FUNC,
               ask="공정흐름의 공정별검사항목으로 활동 행을 만들어 아래에 붙입니다(저장은 따로). 계속할까요?"),
    ]
    jumps = [Jump(id="to_itp", label="ITP관리", target="05-02", **{"from": "head"})]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("tpl_seq"):
            t = s.get(QiItpTpl, int(key["tpl_seq"]))
            if t is None:
                raise NotFound("템플릿이 없습니다. 다시 조회하십시오.")
            return {"head": self._head(s, t), "sheets": {"acts": {"rows": self._acts(s, t.tpl_seq)}}}
        q = select(QiItpTpl).order_by(QiItpTpl.tpl_cd, QiItpTpl.rev_no.desc())
        if cond.get("tpl_cd"):
            q = q.where(QiItpTpl.tpl_cd.contains(cond["tpl_cd"].strip()))
        if cond.get("rev_status"):
            q = q.where(QiItpTpl.rev_status == cond["rev_status"])
        if truth(cond.get("valid_only")):
            q = q.where(QiItpTpl.rev_status == code("1510", "유효", session=s))
        rc = (cond.get("routing_cd") or "").strip()
        rows = [{c.name: getattr(t, c.name) for c in TPL_COLS} for t in s.scalars(q) if not rc or rc in ts.split_routings(t.routing_cds)]
        return {"head": None, "sheets": {"tpls": {"rows": rows}}}

    def _head(self, s, t: QiItpTpl) -> dict:
        who = user_labels(s, {t.created_by, t.approved_by})
        h = {c.name: getattr(t, c.name, None) for c in HEAD_FIELDS if c.name not in ("created_by_nm", "approved_by_nm")}
        h.update(created_by_nm=who.get(t.created_by), approved_by_nm=who.get(t.approved_by))
        return h

    def _acts(self, s, tpl_seq: int) -> list[dict]:
        rows = [{c.name: getattr(a, c.name) for c in ACT_COLS} for a in ts.acts_of(tpl_seq, s)]
        return fill_help(s, rows, "insp_item_seq", "qi_insp_item")

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        require_func(ctx, ts.EDIT_FUNC, "ITP 템플릿을 저장할")
        if head.get("tpl_seq"):
            t = s.get(QiItpTpl, int(head["tpl_seq"]))
            if t is None:
                raise NotFound("이미 지워졌거나 없는 템플릿입니다. 다시 조회하십시오.")
            check_updated_at(t, head.get("updated_at"))
        ops = [r for r in sheets.get("acts", []) if r.get("_state") in ("A", "U", "D")]
        t = ts.tpl_save(int(head["tpl_seq"]) if head.get("tpl_seq") else None, {k: head.get(k) for k in ts.HEAD_FIELDS if k in head}, ops,
                        tpl_cd=head.get("tpl_cd"), session=s)
        return {"key": {"tpl_seq": t.tpl_seq}, "message": f"저장했습니다. {t.tpl_cd} Rev.{t.rev_no}"}

    # ---------- 처리 버튼 ----------
    def _t(self, ctx: ScreenContext, key: dict | None) -> QiItpTpl:
        t = ctx.session.get(QiItpTpl, int((key or {}).get("tpl_seq") or 0))
        if t is None:
            raise NotFound("템플릿을 먼저 고르십시오.")
        return t

    @staticmethod
    def _open(t: QiItpTpl, msg: str) -> dict:
        return {"message": msg, "open": {"program_id": PID, "key": {"tpl_seq": t.tpl_seq}}}

    def action_revise(self, ctx, key, rows, params) -> dict:
        n = ts.tpl_revise(self._t(ctx, key).tpl_seq, params["change_note"], session=ctx.session)
        return self._open(n, f"Rev.{n.rev_no} 개정을 만들었습니다(작성).")

    def action_submit(self, ctx, key, rows, params) -> dict:
        t = ts.tpl_submit(self._t(ctx, key).tpl_seq, session=ctx.session)
        return self._open(t, f"Rev.{t.rev_no} 검토를 요청했습니다.")

    def action_approve(self, ctx, key, rows, params) -> dict:
        t = ts.tpl_approve(self._t(ctx, key).tpl_seq, ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._open(t, f"Rev.{t.rev_no}를 승인했습니다(유효).")

    def action_reject(self, ctx, key, rows, params) -> dict:
        t = ts.tpl_reject(self._t(ctx, key).tpl_seq, ctx.user, session=ctx.session)
        return self._open(t, f"Rev.{t.rev_no}를 반려했습니다(작성으로 돌아감).")

    def action_obsolete(self, ctx, key, rows, params) -> dict:
        t = self._t(ctx, key)
        n = ts.tpl_obsolete(t.tpl_seq, ctx.user, session=ctx.session)
        return self._open(t, f"{t.tpl_cd}의 개정 {n}건을 폐지했습니다.")

    def action_copy(self, ctx, key, rows, params) -> dict:
        n = ts.tpl_copy(self._t(ctx, key).tpl_seq, params["new_cd"], params.get("new_name"), session=ctx.session)
        return self._open(n, f"{n.tpl_cd}(으)로 복사했습니다(작성).")

    def action_fill_default(self, ctx, key, rows, params) -> dict:
        t = self._t(ctx, key)
        ts._editable(t, ctx.session)
        have = {a.sort_no for a in ts.acts_of(t.tpl_seq, ctx.session)}
        start = (max(have) + 10) if have else 10
        new = ts.tpl_fill_default(t.routing_cds, start=start, session=ctx.session)
        if not new:
            raise Invalid("공정흐름유형의 공정별검사항목이 없어 만들 행이 없습니다.")
        return {"message": f"활동 행 {len(new)}건을 붙였습니다. 고친 뒤 저장하십시오.", "rows": {"acts": [{"_state": "A", **r} for r in new]}}

    # ---------- Jump ----------
    def jump_to_itp(self, ctx, rows) -> dict:
        tpl = (rows or [{}])[0]
        if not tpl.get("tpl_cd"):
            raise Invalid("템플릿을 먼저 고르십시오.")
        return {"cond": {"tpl_cd": tpl["tpl_cd"]}}
