"""01-19 표준류등록 (MES 01 5.19절, 4.6절, 6.7절, 7.10절).

작업표준서·검사기준서의 머리, 개정(작성 → 검토 → 승인 → 유효 → 폐지), 적용 범위를 다룬다.

- 왼쪽 시트 = 문서 목록, 오른쪽 = 머리 + 탭 [개정]·[적용 범위]·[열람]. 공용 화면 틀의 왼쪽 목록 배치(규격 2.5절)다.
- 머리 한 건은 문서(`md_std_doc`) + **지금 만지는 개정**(`md_std_doc_rev`)이다. 개정 칸(Rev·개정상태·바뀐 점·시행일·등급·출처·발췌본 등급 …)은
  탭 [개정]에 놓인다(`head_fields`). 만지는 개정은 진행 중(작성·검토·승인)인 개정, 없으면 유효 개정이고, 탭의 개정 이력에서 다른 개정을
  고를 수 있다(읽기만, `작성`이 아니면 고칠 수 없다).
- 본문 파일은 공용 첨부 부품(머리의 `attach_group_seq` = 만지는 개정의 본문 묶음)이다. 발췌본 파일은 부품이 하나뿐이라
  먼저 본문 묶음에 올린 뒤 [발췌본 지정]으로 발췌본 묶음에 옮긴다(01 12절).
- 규칙(7.10절)은 `doc_services`가 지킨다: 작성 개정만 고침, [승인]은 기능권한(`MD.DOC.APPROVE.WI`/`.IS`)에 작성자가 아닌 사람,
  유효 개정이 있는 문서는 삭제하지 않고 [폐지], 등급은 적용 범위 품목 등급 이상, 출처 `라이선서 제공`은 통제기술이 기본.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import (
    Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, save_rows, screen,
)

from ....lookups import fill_help
from ...sy import attach_services as att
from ...sy.services import code, code_name
from .. import doc_services as ds
from ..models import MdRouting, MdStdDoc, MdStdDocRev, MdStdDocScope
from ._doc_common import user_labels, view_rows

PID = "01-19"
TABLE = "md_std_doc_rev"
KINDS = (ds.KIND_WI, ds.KIND_IS)

REV_FIELDS = [
    F("rev_no", "Rev", readonly=True),
    F("rev_status", "개정상태", "code", major="1510", readonly=True),
    F("change_summary", "바뀐 점", "textarea", required=True, width=6),
    F("effective_from", "시행일", "date", required=True),
    F("sec_grade", "등급", "code", major="1511", required=True),
    F("data_origin", "출처", "code", major="1512", required=True),
    F("grade_reason", "등급 사유"),
    F("extract_grade", "발췌본 등급", "code", major="1511"),
    F("drafted_by_nm", "작성자", readonly=True),
    F("reviewed_by_nm", "검토자", readonly=True),
    F("reviewed_at", "검토일시", "datetime", readonly=True),
    F("approved_by_nm", "승인자", readonly=True),
    F("approved_at", "승인일시", "datetime", readonly=True),
    F("obsoleted_at", "폐지일시", "datetime", readonly=True),
]
HEAD = [
    F("doc_seq", "문서", "int", hidden=True),
    F("rev_seq", "개정", "int", hidden=True),
    F("attach_group_seq", "본문 파일", "int", hidden=True),
    F("extract_attach_group_seq", "발췌본 파일", "int", hidden=True),
    F("doc_kind", "문서종류", "code", major="1509", required=True, key_edit=True, default="@cond.doc_kind"),
    F("doc_no", "문서번호", readonly=True),
    F("title", "제목", required=True, width=4),
    F("main_proc_seq", "주 공정", "help", help="proc", required=True),
    F("owner_dept_cd", "담당 부서"),
    F("ref_doc_text", "참조 문서", width=3),
    F("remark", "비고", width=4),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
    *REV_FIELDS,
]
DOC_COLS = [
    F("doc_seq", "문서", "int", hidden=True),
    F("doc_kind", "문서종류", "code", major="1509", readonly=True, width=80),
    F("doc_no", "문서번호", readonly=True, width=110),
    F("title", "제목", readonly=True, width=240),
    F("main_proc_seq", "주 공정", "help", help="proc", readonly=True, width=90),
    F("cur_rev_no", "유효 Rev", readonly=True, width=70),
    F("effective_from", "시행일", "date", readonly=True, width=90),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("data_origin", "출처", "code", major="1512", readonly=True, width=90),
]
REV_COLS = [
    F("doc_rev_seq", "개정", "int", hidden=True),
    F("rev_no", "Rev", readonly=True, width=50),
    F("status", "개정상태", "code", major="1510", readonly=True, width=70),
    F("effective_from", "시행일", "date", readonly=True, width=90),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("data_origin", "출처", "code", major="1512", readonly=True, width=90),
    F("change_summary", "바뀐 점", readonly=True, width=260),
    F("drafted_by_nm", "작성자", readonly=True, width=80),
    F("approved_by_nm", "승인자", readonly=True, width=80),
    F("approved_at", "승인일시", "datetime", readonly=True, width=130),
    F("obsoleted_at", "폐지일시", "datetime", readonly=True, width=130),
]
SCOPE_COLS = [
    F("scope_seq", "범위", "int", hidden=True),
    F("proc_seq", "공정", "help", help="proc", required=True),
    F("item_seq", "품목", "help", help="item"),
    F("routing_seq", "공정흐름유형", "help", help="routing"),
    F("wc_seq", "워크센터", "help", help="wc"),
    F("remark", "비고", width=200),
]
VIEW_COLS = [
    F("view_seq", "번호", "int", hidden=True),
    F("viewed_at", "열람일시", "datetime", readonly=True, width=140),
    F("channel", "경로", "code", major="1514", readonly=True, width=70),
    F("term_no", "단말", readonly=True, width=100),
    F("worker_no", "사번", readonly=True, width=80),
    F("worker_nm", "작업자", readonly=True, width=80),
    F("rev_no", "Rev", readonly=True, width=50),
    F("result", "결과", "code", major="1513", readonly=True, width=80),
    F("pages_viewed", "본 쪽", readonly=True, width=80),
    F("deny_reason", "거부 사유", readonly=True, width=160),
]
REV_FIELD_NAMES = ("change_summary", "effective_from", "sec_grade", "data_origin", "extract_grade")


def fill_routing(s, rows: list[dict]) -> None:
    ids = {r.get("routing_seq") for r in rows if r.get("routing_seq")}
    names = {x.routing_seq: x for x in s.scalars(select(MdRouting).where(MdRouting.routing_seq.in_(ids)))} if ids else {}
    for r in rows:
        x = names.get(r.get("routing_seq"))
        r["routing_cd"] = x.routing_cd if x else None
        r["routing_nm"] = x.routing_name if x else None


def working_rev(s, doc: MdStdDoc) -> MdStdDocRev | None:
    """진행 중인 개정(작성·검토·승인) → 유효 개정 → 가장 나중 개정."""
    live = [code("1510", n, session=s) for n in ds.IN_PROGRESS]
    q = select(MdStdDocRev).where(MdStdDocRev.doc_seq == doc.doc_seq)
    r = s.scalars(q.where(MdStdDocRev.status.in_(live)).order_by(MdStdDocRev.doc_rev_seq.desc()).limit(1)).first()
    if r is None and doc.current_rev_seq:
        r = s.get(MdStdDocRev, doc.current_rev_seq)
    return r or s.scalars(q.order_by(MdStdDocRev.doc_rev_seq.desc()).limit(1)).first()


@screen(PID)
class StdDocScreen(Screen):
    module = "md"
    name = "표준류등록"
    kind = "입력"
    actions = [
        Action(id="new_rev", label="신규 개정", scope="doc"),
        Action(id="submit", label="검토 요청", scope="doc", ask="이 개정의 검토를 요청하시겠습니까?"),
        Action(id="reject", label="반려", scope="doc", ask="이 개정을 반려하시겠습니까?"),
        Action(id="approve", label="승인", scope="doc", ask="이 개정을 승인하시겠습니까?"),
        Action(id="obsolete", label="폐지", scope="doc", ask="문서를 폐지하시겠습니까? 모든 개정이 폐지됩니다."),
        Action(id="view", label="보기", need="read", scope="doc"),
        Action(id="set_extract", label="발췌본 지정", scope="doc", params=[
            F("serl", "발췌본으로 옮길 본문 파일 순번", "int", required=True),
            F("extract_grade", "발췌본 등급", "code", major="1511", required=True)]),
    ]
    jumps = [Jump(id="to_views", label="문서열람기록조회", target="01-21", **{"from": "head"})]
    cond = [
        F("doc_kind", "문서종류", "code", major="1509", required=True),
        F("proc_seq", "공정", "help", help="proc"),
        F("item_seq", "품목", "help", help="item"),
        F("doc_no", "문서번호"),
        F("title", "제목"),
        F("rev_status", "개정상태", "code", major="1510"),
        F("incl_obsolete", "폐지 포함", "check"),
    ]
    layout = Layout(left=["docs"], left_width=470)
    head = Head(key=["doc_seq"], fields=HEAD)
    tabs = [
        Tab(id="rev", label="개정", blocks=["revs"], head_fields=[f.name for f in REV_FIELDS]),
        Tab(id="scope", label="적용 범위", blocks=["scope"]),
        Tab(id="views", label="열람", blocks=["views"]),
    ]
    sheets = [
        Sheet(id="docs", label="문서", key=["doc_seq"], columns=DOC_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="revs", label="개정 이력", key=["doc_rev_seq"], columns=REV_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="scope", label="적용 범위", key=["scope_seq"], columns=SCOPE_COLS),
        Sheet(id="views", label="최근 열람 30건", key=["view_seq"], columns=VIEW_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    attach = True
    attach_source = (TABLE, "doc_rev_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        kind = ds.kind_name(cond["doc_kind"], s)
        if kind not in KINDS:
            raise Invalid("문서종류는 작업표준서·검사기준서입니다.")
        if key:
            return self._one(s, key)
        return {"sheets": {"docs": {"rows": self._docs(s, kind, cond)}}}

    def _docs(self, s, kind: str, cond: dict) -> list[dict]:
        q = select(MdStdDoc).where(MdStdDoc.doc_kind == code("1509", kind, session=s)).order_by(MdStdDoc.doc_no)
        if not cond.get("incl_obsolete"):
            q = q.where(MdStdDoc.use_yn == True)  # noqa: E712
        if cond.get("doc_no"):
            q = q.where(MdStdDoc.doc_no.contains(cond["doc_no"].strip()))
        if cond.get("title"):
            q = q.where(MdStdDoc.title.contains(cond["title"].strip()))
        if cond.get("proc_seq"):
            sub = select(MdStdDocScope.doc_seq).where(MdStdDocScope.proc_seq == int(cond["proc_seq"]))
            q = q.where((MdStdDoc.main_proc_seq == int(cond["proc_seq"])) | MdStdDoc.doc_seq.in_(sub))
        if cond.get("item_seq"):
            it = int(cond["item_seq"])
            sub = select(MdStdDocScope.doc_seq).where((MdStdDocScope.item_seq == it) | MdStdDocScope.item_seq.is_(None))
            q = q.where(MdStdDoc.doc_seq.in_(sub))
        if cond.get("rev_status"):
            q = q.where(MdStdDoc.doc_seq.in_(select(MdStdDocRev.doc_seq).where(MdStdDocRev.status == cond["rev_status"])))
        rows = []
        for d in s.scalars(q):
            cur = s.get(MdStdDocRev, d.current_rev_seq) if d.current_rev_seq else working_rev(s, d)
            rows.append({"doc_seq": d.doc_seq, "doc_kind": d.doc_kind, "doc_no": d.doc_no, "title": d.title,
                         "main_proc_seq": d.main_proc_seq,
                         "cur_rev_no": cur.rev_no if cur and d.current_rev_seq else None,
                         "effective_from": cur.effective_from if cur else None,
                         "sec_grade": cur.sec_grade if cur else None, "data_origin": cur.data_origin if cur else None})
        fill_help(s, rows, "main_proc_seq", "proc")
        return rows

    def _head_row(self, s, doc: MdStdDoc, rev: MdStdDocRev | None) -> dict:
        h = {"doc_seq": doc.doc_seq, "doc_kind": doc.doc_kind, "doc_no": doc.doc_no, "title": doc.title,
             "main_proc_seq": doc.main_proc_seq, "owner_dept_cd": doc.owner_dept_cd, "ref_doc_text": doc.ref_doc_text,
             "remark": doc.remark, "updated_at": doc.updated_at, "rev_seq": None, "attach_group_seq": None,
             "extract_attach_group_seq": None}
        if rev is not None:
            who = user_labels(s, {rev.drafted_by, rev.reviewed_by, rev.approved_by})
            h.update(rev_seq=rev.doc_rev_seq, attach_group_seq=rev.attach_group_seq,
                     extract_attach_group_seq=rev.extract_attach_group_seq, rev_no=rev.rev_no, rev_status=rev.status,
                     change_summary=rev.change_summary, effective_from=rev.effective_from, sec_grade=rev.sec_grade,
                     data_origin=rev.data_origin, extract_grade=rev.extract_grade,
                     drafted_by_nm=who.get(rev.drafted_by), reviewed_by_nm=who.get(rev.reviewed_by),
                     reviewed_at=rev.reviewed_at, approved_by_nm=who.get(rev.approved_by), approved_at=rev.approved_at,
                     obsoleted_at=rev.obsoleted_at)
        fill_help(s, [h], "main_proc_seq", "proc")
        return h

    def _one(self, s, key: dict) -> dict:
        rev = None
        if key.get("doc_rev_seq"):
            rev = s.get(MdStdDocRev, int(key["doc_rev_seq"]))
            if rev is None:
                raise NotFound("개정이 없습니다. 다시 조회하십시오.")
            doc = s.get(MdStdDoc, rev.doc_seq)
        else:
            doc = s.get(MdStdDoc, int(key["doc_seq"]))
            if doc is None:
                raise NotFound("문서가 없습니다. 다시 조회하십시오.")
            rev = working_rev(s, doc)
        revs = list(s.scalars(select(MdStdDocRev).where(MdStdDocRev.doc_seq == doc.doc_seq)
                              .order_by(MdStdDocRev.doc_rev_seq.desc())))
        who = user_labels(s, {r.drafted_by for r in revs} | {r.approved_by for r in revs})
        rev_rows = [{"doc_rev_seq": r.doc_rev_seq, "rev_no": r.rev_no, "status": r.status,
                     "effective_from": r.effective_from, "sec_grade": r.sec_grade, "data_origin": r.data_origin,
                     "change_summary": r.change_summary, "drafted_by_nm": who.get(r.drafted_by),
                     "approved_by_nm": who.get(r.approved_by), "approved_at": r.approved_at,
                     "obsoleted_at": r.obsoleted_at} for r in revs]
        scopes = [{"scope_seq": x.scope_seq, "proc_seq": x.proc_seq, "item_seq": x.item_seq, "routing_seq": x.routing_seq,
                   "wc_seq": x.wc_seq, "remark": x.remark}
                  for x in s.scalars(select(MdStdDocScope).where(MdStdDocScope.doc_seq == doc.doc_seq)
                                     .order_by(MdStdDocScope.scope_seq))]
        for f, k in (("proc_seq", "proc"), ("item_seq", "item"), ("wc_seq", "wc")):
            fill_help(s, scopes, f, k)
        fill_routing(s, scopes)
        views = view_rows(s, TABLE, [r.doc_rev_seq for r in revs], {r.doc_rev_seq: r.rev_no for r in revs})
        return {"head": self._head_row(s, doc, rev),
                "sheets": {"revs": {"rows": rev_rows}, "scope": {"rows": scopes}, "views": {"rows": views}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        errs = Errors()
        is_new = not head.get("doc_seq")
        if is_new:
            kind = ds.kind_name(head.get("doc_kind"), s)
            if kind not in KINDS:
                raise Invalid("문서종류는 작업표준서·검사기준서입니다.")
            doc = ds.std_doc_create(kind, head.get("title"), int(head["main_proc_seq"]),
                                    owner_dept_cd=head.get("owner_dept_cd"), ref_doc_text=head.get("ref_doc_text"),
                                    remark=head.get("remark"), session=s)
            rev = ds.rev_create(kind, doc.doc_seq, change_summary=head.get("change_summary") or "",
                                effective_from=head.get("effective_from"), sec_grade=head.get("sec_grade"),
                                data_origin=head.get("data_origin"), extract_grade=head.get("extract_grade"),
                                attach_group_seq=head.get("attach_group_seq"), grade_reason=head.get("grade_reason"),
                                session=s)
        else:
            doc = s.get(MdStdDoc, int(head["doc_seq"]))
            if doc is None:
                raise NotFound("문서가 없습니다. 다시 조회하십시오.")
            kind = code_name(doc.doc_kind, session=s)
            check_updated_at(doc, head.get("updated_at"))
            apply(doc, head, [f for f in HEAD[:11]], is_new=False)
            rev = s.get(MdStdDocRev, int(head["rev_seq"])) if head.get("rev_seq") else None
            if rev is not None and rev.doc_seq != doc.doc_seq:
                raise Invalid("이 문서의 개정이 아닙니다.")
            if rev is not None:
                self._apply_rev(s, doc, rev, head, errs)
        errs.raise_if_any()
        save_rows(s, MdStdDocScope, sheets.get("scope", []), parent={"doc_seq": doc.doc_seq}, fields=SCOPE_COLS,
                  block="scope", serl=None, key=["scope_seq"], validate=lambda r, i, e: self._check_scope(s, r, i, e))
        s.flush()
        if rev is not None and code_name(rev.status, session=s) == "작성":  # 적용 범위가 바뀌면 등급 하한도 달라진다
            ds.check_rev_grade(s, kind, doc.doc_seq, rev, grade_reason=head.get("grade_reason"))
        s.flush()
        return {"key": {"doc_seq": doc.doc_seq}, "message": f"저장했습니다. 문서번호 {doc.doc_no}"}

    @staticmethod
    def _apply_rev(s, doc: MdStdDoc, rev: MdStdDocRev, head: dict, errs: Errors) -> None:
        changed = False
        for name in REV_FIELD_NAMES:
            if name in head and (head[name] or None) != (getattr(rev, name) or None):
                changed = True
        if not changed:
            return
        if code_name(rev.status, session=s) != "작성":
            raise Conflict("작성 상태의 개정만 고칠 수 있습니다. [신규 개정]으로 새 개정을 만드십시오.")
        for name in ("sec_grade", "data_origin", "extract_grade"):
            if name in head:
                head[name] = head[name] or None
        rev.change_summary = head.get("change_summary") or ""
        rev.effective_from = head["effective_from"]
        rev.sec_grade, rev.data_origin = head["sec_grade"], head["data_origin"]
        rev.extract_grade = head.get("extract_grade")
        if rev.extract_grade and not rev.extract_attach_group_seq:
            errs.add("head", None, "extract_grade", "발췌본 파일이 없습니다. 본문 묶음에 올린 뒤 [발췌본 지정]을 쓰십시오.")
        att.attach_raise_grade(rev.attach_group_seq, rev.sec_grade, session=s) if rev.attach_group_seq else None

    @staticmethod
    def _check_scope(s, row: dict, i: int, errs: Errors) -> None:
        from ..models import MdProc

        if s.get(MdProc, int(row["proc_seq"])) is None:
            errs.add("scope", i, "proc_seq", "없는 공정입니다.")

    # ---------------------------------------------------------------- 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        doc = ctx.session.get(MdStdDoc, int(key["doc_seq"]))
        if doc is None:
            raise NotFound("문서가 없습니다.")
        no = doc.doc_no
        ds.doc_delete(code_name(doc.doc_kind, session=ctx.session), doc.doc_seq, session=ctx.session)
        return {"message": f"문서 {no}를 삭제했습니다."}

    # ---------------------------------------------------------------- 처리 버튼
    def _target(self, ctx: ScreenContext, key: dict | None, *, status: str | None = None):
        """처리 대상 (문서, 개정). `key`에 개정 키가 있으면 그 개정, 없으면 만지는 개정."""
        s = ctx.session
        if not key:
            raise Invalid("문서를 먼저 고르십시오.")
        if key.get("doc_rev_seq"):
            rev = s.get(MdStdDocRev, int(key["doc_rev_seq"]))
            if rev is None:
                raise NotFound("개정이 없습니다.")
            return s.get(MdStdDoc, rev.doc_seq), rev
        doc = s.get(MdStdDoc, int(key["doc_seq"]))
        if doc is None:
            raise NotFound("문서가 없습니다.")
        rev = working_rev(s, doc)
        if rev is None or (status and code_name(rev.status, session=s) != status):
            raise Conflict(f"'{status}' 상태의 개정이 없습니다." if status else "개정이 없습니다.")
        return doc, rev

    @staticmethod
    def _open(doc: MdStdDoc, message: str) -> dict:
        return {"message": message, "open": {"program_id": PID, "key": {"doc_seq": doc.doc_seq}}}

    def action_new_rev(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        doc = s.get(MdStdDoc, int((key or {}).get("doc_seq") or 0))
        if doc is None:
            raise NotFound("문서가 없습니다.")
        if not doc.use_yn:
            raise Conflict("폐지된 문서입니다.")
        rev = ds.rev_create(code_name(doc.doc_kind, session=s), doc.doc_seq, session=s)
        return self._open(doc, f"Rev.{rev.rev_no} 개정을 만들었습니다(작성).")

    def action_submit(self, ctx: ScreenContext, key, rows, params) -> dict:
        doc, rev = self._target(ctx, key, status="작성")
        ds.rev_submit(code_name(doc.doc_kind, session=ctx.session), rev.doc_rev_seq, session=ctx.session)
        return self._open(doc, f"Rev.{rev.rev_no} 검토를 요청했습니다.")

    def action_reject(self, ctx: ScreenContext, key, rows, params) -> dict:
        doc, rev = self._target(ctx, key, status="검토")
        ds.rev_reject(code_name(doc.doc_kind, session=ctx.session), rev.doc_rev_seq, ctx.user, session=ctx.session)
        return self._open(doc, f"Rev.{rev.rev_no}를 반려했습니다(작성으로 돌아감).")

    def action_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        doc, rev = self._target(ctx, key, status="검토")
        ds.rev_approve(code_name(doc.doc_kind, session=ctx.session), rev.doc_rev_seq, ctx.user, session=ctx.session)
        now = code_name(rev.status, session=ctx.session)
        return self._open(doc, f"Rev.{rev.rev_no}를 승인했습니다({now}).")

    def action_obsolete(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        doc = s.get(MdStdDoc, int((key or {}).get("doc_seq") or 0))
        if doc is None:
            raise NotFound("문서가 없습니다.")
        ds.doc_obsolete(code_name(doc.doc_kind, session=s), doc.doc_seq, ctx.user, session=s)
        return self._open(doc, f"문서 {doc.doc_no}를 폐지했습니다.")

    def action_set_extract(self, ctx: ScreenContext, key, rows, params) -> dict:
        doc, rev = self._target(ctx, key, status="작성")
        if code_name(doc.doc_kind, session=ctx.session) != ds.KIND_WI:
            raise Invalid("발췌본은 작업표준서만 둘 수 있습니다.")
        ds.rev_extract_from_body(rev.doc_rev_seq, int(params["serl"]), params["extract_grade"], session=ctx.session)
        return self._open(doc, "발췌본으로 옮겼습니다.")

    def action_view(self, ctx: ScreenContext, key, rows, params) -> dict:
        doc, rev = self._target(ctx, key)
        files = [f for f in att.attach_list(rev.attach_group_seq, session=ctx.session)]
        if not files:
            raise Invalid("볼 파일이 없습니다. 본문 파일을 먼저 올리십시오.")
        # 열람 판정·기록은 첨부 API가 한다(7.10·7.11절). 등급이 높으면 워터마크를 덮은 쪽 이미지가 열린다.
        f = files[0]
        return {"message": "문서를 엽니다.",
                "open_url": f"/api/v1/mes/sy/attach/{f['attach_group_seq']}/{f['serl']}?program_id={PID}"}

    def jump_to_views(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        no = (rows[0].get("doc_no") if rows else None) or None
        today = clock.today()
        c = {"viewed_from": today.replace(day=1), "viewed_to": today}
        if no:
            c["doc_no"] = no
        return {"cond": c}
