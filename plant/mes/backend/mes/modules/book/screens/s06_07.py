"""06-07 데이터북템플릿등록 (MES 06 5.7절, 6.4절 `db_tmpl`·`db_tmpl_sec`, 8.1~8.2절).

- 설정 화면. 왼쪽 시트 `tmpls` = 템플릿 개정 목록, 오른쪽 = 머리(개정 한 건) + 시트 `secs`(목차 항목). 규칙은 `tmpl_services`(머리말 표)가 지킨다.
- 개정 흐름: 작성 → [승인] → 유효, [개정]으로 새 Rev. 작성이 아닌 개정(유효 포함)과 데이터북이 쓰는 개정은 고칠 수 없다(409).
  승인·폐지는 `DB.TMPL.APPROVE`(작성한 사람 아님), 저장·개정·복사는 `DB.TMPL.EDIT`.
- 조회조건은 5.7절대로 템플릿 코드·개정상태 둘이다(06 3.1절의 "첫 칸 공장"은 `db_tmpl`에 공장 칸이 없어 두지 않는다, 12절).
- 5.7절 시트의 `해당없음 자동 판정`은 6.4절의 값(`PWHT없음`·`원자재없음`)을 쓴다(화면 글 `PWHT요구없음`·`원자재투입없음`과 6.4·7.10절이 다르다, 12절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Forbidden, NotFound
from plant_common.screen import Action, F, Head, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...md.screens._doc_common import user_labels
from ...sy.services import code, has_func
from .. import tmpl_services as ts
from ..models import DbTmpl

PID = "06-07"


def _require(ctx: ScreenContext, func_cd: str, what: str) -> None:
    if not has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


HEAD_FIELDS = [
    F("tmpl_seq", "템플릿", "int", hidden=True),
    F("tmpl_cd", "템플릿 코드", required=True, key_edit=True),
    F("tmpl_name", "템플릿 이름", required=True, width=3),
    F("rev_no", "Rev", "int", readonly=True),
    F("rev_status", "개정상태", "code", major="1510", readonly=True),
    F("apply_pjt_prefix", "적용 규칙", width=3),
    F("effective_date", "시행일", "date", required=True),
    F("created_by_nm", "작성한 사람", readonly=True),
    F("approved_by_nm", "승인한 사람", readonly=True),
    F("approved_at", "승인일시", "datetime", readonly=True),
    F("rev_reason", "개정 사유", "textarea", width=4),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
TMPL_COLS = [
    F("tmpl_seq", "템플릿", "int", hidden=True),
    F("tmpl_cd", "템플릿 코드", readonly=True, width=120),
    F("tmpl_name", "템플릿 이름", readonly=True, width=170),
    F("rev_no", "Rev", "int", readonly=True, width=45),
    F("rev_status", "개정상태", "code", major="1510", readonly=True, width=70),
]
SEC_COLS = [
    F("sec_no", "순번", required=True, width=55),
    F("sec_name", "목차 항목 이름", required=True, width=260),
    F("req_kind", "요구", "code", major="6511", required=True, width=90),
    F("src_kind", "수집원천", "code", major="6513", required=True, width=130),
    F("src_filter", "수집 조건", width=100),
    F("na_rule", "해당없음 자동 판정", "select", width=120, options=[{"value": v, "label": v} for v in ts.NA_RULES], default="없음"),
    F("guide_text", "목차 출력 안내 글", width=220),
    F("print_order", "출력 순서", "int", width=70),
]


@screen(PID)
class TmplScreen(Screen):
    module = "db"
    name = "데이터북템플릿등록"
    kind = "설정"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        F("tmpl_cd", "템플릿 코드"),
        F("rev_status", "개정상태", "code", major="1510"),
    ]
    layout = Layout(left=["tmpls"], left_width=420)
    head = Head(key=["tmpl_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="secs", label="목차 항목", blocks=["secs"])]
    sheets = [
        Sheet(id="tmpls", label="템플릿", key=["tmpl_seq"], columns=TMPL_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="secs", label="목차 항목", key=["sec_no"], columns=SEC_COLS),
    ]
    actions = [
        Action(id="revise", label="개정", scope="doc", action_cd=ts.EDIT_FUNC, params=[F("rev_reason", "개정 사유", "textarea", required=True)],
               ask="유효 Rev를 복사해 새 Rev를 작성합니다. 계속할까요?"),
        Action(id="approve", label="승인", scope="doc", action_cd=ts.APPROVE_FUNC,
               ask="이 개정을 승인하시겠습니까? 승인하면 유효가 되고 앞 Rev는 폐지됩니다. 이미 만든 데이터북은 그대로입니다."),
        Action(id="retire", label="폐지", scope="doc", action_cd=ts.APPROVE_FUNC,
               ask="템플릿의 모든 개정이 폐지됩니다. 이미 만든 데이터북은 그대로입니다. 계속할까요?"),
        Action(id="copy", label="복사", scope="doc", action_cd=ts.EDIT_FUNC,
               params=[F("new_cd", "새 템플릿 코드", required=True), F("new_name", "새 템플릿 이름")]),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("tmpl_seq"):
            t = s.get(DbTmpl, int(key["tmpl_seq"]))
            if t is None:
                raise NotFound("템플릿이 없습니다. 다시 조회하십시오.")
            return {"head": self._head(s, t), "sheets": {"secs": {"rows": self._secs(s, t.tmpl_seq)}}}
        q = select(DbTmpl).order_by(DbTmpl.tmpl_cd, DbTmpl.rev_no.desc())
        if cond.get("tmpl_cd"):
            q = q.where(DbTmpl.tmpl_cd.contains(cond["tmpl_cd"].strip()))
        if cond.get("rev_status"):
            q = q.where(DbTmpl.rev_status == cond["rev_status"])
        return {"head": None, "sheets": {"tmpls": {"rows": [{c.name: getattr(t, c.name) for c in TMPL_COLS} for t in s.scalars(q)]}}}

    def _head(self, s, t: DbTmpl) -> dict:
        who = user_labels(s, {t.created_by, t.approved_by})
        h = {c.name: getattr(t, c.name, None) for c in HEAD_FIELDS if c.name not in ("created_by_nm", "approved_by_nm")}
        h.update(created_by_nm=who.get(t.created_by), approved_by_nm=who.get(t.approved_by))
        return h

    def _secs(self, s, tmpl_seq: int) -> list[dict]:
        return [{c.name: getattr(x, c.name) for c in SEC_COLS} for x in ts.secs_of(tmpl_seq, s)]

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        _require(ctx, ts.EDIT_FUNC, "데이터북 템플릿을 저장할")
        if head.get("tmpl_seq"):
            t = s.get(DbTmpl, int(head["tmpl_seq"]))
            if t is None:
                raise NotFound("이미 지워졌거나 없는 템플릿입니다. 다시 조회하십시오.")
            check_updated_at(t, head.get("updated_at"))
        ops = [r for r in sheets.get("secs", []) if r.get("_state") in ("A", "U", "D")]
        t = ts.tmpl_save(int(head["tmpl_seq"]) if head.get("tmpl_seq") else None, {k: head.get(k) for k in ts.HEAD_FIELDS if k in head}, ops,
                         tmpl_cd=head.get("tmpl_cd"), session=s)
        return {"key": {"tmpl_seq": t.tmpl_seq}, "message": f"저장했습니다. {t.tmpl_cd} Rev.{t.rev_no}"}

    # ---------- 처리 버튼 ----------
    def _t(self, ctx: ScreenContext, key: dict | None) -> DbTmpl:
        t = ctx.session.get(DbTmpl, int((key or {}).get("tmpl_seq") or 0))
        if t is None:
            raise NotFound("템플릿을 먼저 고르십시오.")
        return t

    @staticmethod
    def _open(t: DbTmpl, msg: str) -> dict:
        return {"message": msg, "open": {"program_id": PID, "key": {"tmpl_seq": t.tmpl_seq}}}

    def action_revise(self, ctx, key, rows, params) -> dict:
        n = ts.tmpl_revise(self._t(ctx, key).tmpl_seq, params["rev_reason"], session=ctx.session)
        return self._open(n, f"Rev.{n.rev_no} 개정을 만들었습니다(작성).")

    def action_approve(self, ctx, key, rows, params) -> dict:
        t = ts.tmpl_approve(self._t(ctx, key).tmpl_seq, ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._open(t, f"Rev.{t.rev_no}를 승인했습니다(유효).")

    def action_retire(self, ctx, key, rows, params) -> dict:
        t = self._t(ctx, key)
        n = ts.tmpl_retire(t.tmpl_seq, ctx.user, session=ctx.session)
        return self._open(t, f"{t.tmpl_cd}의 개정 {n}건을 폐지했습니다.")

    def action_copy(self, ctx, key, rows, params) -> dict:
        n = ts.tmpl_copy(self._t(ctx, key).tmpl_seq, params["new_cd"], params.get("new_name"), session=ctx.session)
        return self._open(n, f"{n.tmpl_cd}(으)로 복사했습니다(작성).")
