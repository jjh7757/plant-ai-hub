"""06-04 추적조사 (MES 06 5.4절, 7.7절, 4.5절 상태) — 입력·처리 화면. 자재 결함 통보·용접사 자격 취소 같은 계기로 정추적의 영향 범위를 **저장 때의 사본**으로 남기고
행마다 조치(영향없음·재검사·부적합발행·격리·발주처통보)와 판단 근거를 적는다.

- 왼쪽 목록 `cases`(조회조건에 맞는 조사), 오른쪽 머리 + 시트 `items`(영향 행) + 통보 문서 첨부.
- [신규]·[저장]: 머리(계기★·접수일★·통보 내용★·시작 구분★·시작 값★·담당자★)와 영향 행의 조치·판단 근거·후속 번호를 저장한다. 번호는 첫 저장 때 `next_no('TR_CASE', 접수일)`.
  영향 범위를 저장한 뒤에는 시작·기간을 바꾸지 못한다(서비스 규칙).
- [영향 범위 저장]: `trace_forward`를 돌려 이음·피스·식별표·생산 Lot·호기 행을 저장한다. [다시 계산]: 없던 행만 더한다. [조치 일괄]: 고른 행에 같은 조치.
- [종결]·[재개]: 기능 `TR.CASE.CLOSE`(품질책임자). 그 밖의 쓰기는 기능 `TR.CASE`(품질책임자·검사원·용접관리, 8.2절).
- [부적합 발행]·[검사 요청]은 05의 창을 여는 버튼이다. 05의 `ncr_create` 관리 화면 창·05-04가 아직 이 화면에서 쓰는 모양으로 열리지 않아 Jump로 05-10·05-04를 연다(12절).
  창에서 돌아온 번호는 시트의 `후속 번호`에 적고 저장한다(실제 번호가 있어야 저장된다, 규칙 ②).
- 데이터 권한(8.3절): 조회는 읽기 공장, 쓰기·처리는 쓰기 공장(403). 조사의 등급은 대상 호기 등급 중 가장 높은 것이고 통보 문서 첨부는 그 등급 이상이다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, screen

from ...md.models import MdItem, MdWorker
from ...md.screens._common import need_write_plant
from ...sy.services import code, code_name, has_func
from .. import survey_services as sv
from ..models import TrCase, TrCaseItem
from ._common import need_read_plant, plant_cond, truth

PID = "06-04"
FUNC, FUNC_CLOSE = "TR.CASE", "TR.CASE.CLOSE"

CASE_COLS = [
    F("case_seq", "조사", "int", hidden=True), F("case_no", "조사번호", readonly=True, width=110), F("recv_date", "접수일", "date", readonly=True, width=90),
    F("trigger", "계기", "code", major="6507", readonly=True, width=90), F("status", "상태", "code", major="6508", readonly=True, width=65),
    F("start_text", "시작", readonly=True, width=170), F("undecided", "미정 행", "int", readonly=True, width=60),
]
ITEM_COLS = [
    F("line_no", "행", "int", readonly=True, width=40), F("node_kind", "마디종류", "code", major="6501", readonly=True, width=70),
    F("node_key", "번호", readonly=True, width=160), F("item_name", "품명", readonly=True, width=180), F("pjt_no", "프로젝트", readonly=True, width=110),
    F("unit_no", "호기", readonly=True, width=120), F("state_text", "저장 때 상태", readonly=True, width=80), F("book_text", "데이터북", readonly=True, width=150),
    F("action", "조치", "code", major="6509", required=True, width=80), F("reason", "판단 근거", width=240), F("follow_no", "후속 번호", width=120),
    F("acted_by_nm", "조치한 사람", readonly=True, width=80), F("acted_at", "조치일시", "datetime", readonly=True, width=130),
    F("added_by_recalc", "다시 계산으로 더함", "check", readonly=True, width=80),
]


def require_func(ctx: ScreenContext, func_cd: str, what: str) -> None:
    if not has_func(ctx.user, func_cd, session=ctx.session):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


@screen(PID)
class SurveyScreen(Screen):
    module = "tr"
    name = "추적조사"
    kind = "입력"
    buttons = ["new", "query", "save"]
    attach = True
    attach_source = ("tr_case", "case_seq")
    actions = [
        Action(id="save_scope", label="영향 범위 저장", scope="doc", ask="정추적을 돌려 영향 범위를 저장합니다. 저장한 뒤에는 시작·기간을 바꿀 수 없습니다.", action_cd=FUNC),
        Action(id="recalc", label="다시 계산", scope="doc", action_cd=FUNC),
        Action(id="bulk", label="조치 일괄", scope="rows", action_cd=FUNC,
               params=[F("action", "조치", "code", major="6509", required=True), F("reason", "판단 근거"), F("follow_no", "후속 번호")]),
        Action(id="close", label="종결", scope="doc", action_cd=FUNC_CLOSE, params=[F("conclusion", "결론", "textarea", required=True)]),
        Action(id="reopen", label="재개", scope="doc", action_cd=FUNC_CLOSE, params=[F("reason", "재개 사유", required=True)]),
    ]
    jumps = [
        Jump(id="to_forward", label="정추적", target="06-01", **{"from": "head"}),
        Jump(id="to_print", label="출력", target="06-05", **{"from": "head"}),
        Jump(id="to_ncr", label="부적합관리", target="05-10", **{"from": "items"}),
        Jump(id="to_req", label="검사 요청", target="05-04", **{"from": "items"}),
    ]
    cond = [
        plant_cond(),
        F("recv_from", "접수일(부터)", "date"), F("recv_to", "접수일(까지)", "date"),
        F("trigger", "계기", "code", major="6507"), F("status", "상태", "code", major="6508"),
        F("start_key", "시작 값"), F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("case_no", "조사번호"),
    ]
    layout = Layout(left=["cases"], left_width=470)
    head = Head(key=["case_seq"], fields=[
        F("case_seq", "조사", "int", hidden=True),
        F("plant_seq", "공장", "int", hidden=True),
        F("case_no", "조사번호", readonly=True),
        F("trigger", "계기", "code", major="6507", required=True),
        F("recv_date", "접수일", "date", required=True, default="today"),
        F("notifier_cust_cd", "통보처(거래처 코드)"),
        F("notifier_text", "통보처(글)"),
        F("notice_text", "통보 내용", "textarea", required=True),
        F("start_kind", "시작 구분", "select", required=True, options=[{"value": k, "label": k} for k in
                                                                         ("용해번호", "자재Lot", "식별표", "피스", "생산Lot", "용접사", "WPS", "용접재료", "PWHT차지")]),
        F("start_key", "시작 값", required=True),
        F("from_date", "기록 기간(부터)", "date"), F("to_date", "기록 기간(까지)", "date"),
        F("owner_worker_seq", "담당자", "help", help="worker", required=True),
        F("status", "상태", "code", major="6508", readonly=True),
        F("saved_at", "영향 범위 저장일시", "datetime", readonly=True),
        F("index_as_of", "색인 기준 시각", "datetime", readonly=True),
        F("conclusion", "결론", "textarea", readonly=True),
        F("closed_by_nm", "종결한 사람", readonly=True), F("closed_at", "종결일시", "datetime", readonly=True),
        F("reopen_reason", "재개 사유", readonly=True),
        F("sec_grade", "등급", "code", major="1511", readonly=True),
        F("attach_group_seq", "통보 문서", "int", hidden=True),
    ])
    sheets = [
        Sheet(id="cases", label="조사 목록", key=["case_seq"], columns=CASE_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="items", label="영향 행", key=["line_no"], columns=ITEM_COLS, editable=True, row_add=False, row_delete=False),
    ]

    # ---------------------------------------------------------------- 조회
    def _case_rows(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        q = select(TrCase).where(TrCase.plant_seq == cond["plant_seq"])
        if cond.get("recv_from"):
            q = q.where(TrCase.recv_date >= cond["recv_from"])
        if cond.get("recv_to"):
            q = q.where(TrCase.recv_date <= cond["recv_to"])
        for k in ("trigger", "status"):
            if cond.get(k):
                q = q.where(getattr(TrCase, k) == cond[k])
        if cond.get("start_key"):
            q = q.where(TrCase.start_key.contains(str(cond["start_key"]).strip()))
        if cond.get("case_no"):
            q = q.where(TrCase.case_no.contains(str(cond["case_no"]).strip()))
        cases = list(s.scalars(q.order_by(TrCase.case_no.desc())))
        und = code("6509", "미정", session=s)
        pn = {c.case_seq: c for c in cases}
        unit_f, pjt_f = cond.get("unit_no"), cond.get("pjt_no")
        if unit_f or pjt_f:  # 조사 행의 호기·프로젝트로 거른다
            iq = select(TrCaseItem.case_seq).where(TrCaseItem.case_seq.in_(list(pn) or [0]))
            if unit_f:
                iq = iq.where(TrCaseItem.unit_no == unit_f)
            if pjt_f:
                iq = iq.where(TrCaseItem.pjt_no == pjt_f)
            keep = set(s.scalars(iq))
            cases = [c for c in cases if c.case_seq in keep]
        counts = {seq: n for seq, n in s.execute(select(TrCaseItem.case_seq, func.count()).where(TrCaseItem.action == und, TrCaseItem.case_seq.in_(list(pn) or [0]))
                                                 .group_by(TrCaseItem.case_seq))}
        return [{"case_seq": c.case_seq, "case_no": c.case_no, "recv_date": c.recv_date, "trigger": c.trigger, "status": c.status,
                 "start_text": f"{code_name(c.start_kind, session=s)} {c.start_key}", "undecided": counts.get(c.case_seq, 0)} for c in cases]

    def _open(self, ctx: ScreenContext, case_seq: int) -> dict:
        s = ctx.session
        c = sv.case_get(case_seq, session=s)
        need_read_plant(ctx, c.plant_seq)
        names = {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_({i.acted_by for i in sv.items_of(case_seq, session=s)
                                                                                                           if i.acted_by} or {0})))}
        from ...sy.admin_services import user_names

        un = user_names(s, {c.closed_by})
        head = {k.key: getattr(c, k.key) for k in c.__mapper__.column_attrs}
        head.update(attach_group_seq=c.notice_attach_group_seq, closed_by_nm=un.get(c.closed_by), start_kind=code_name(c.start_kind, session=s))
        items = []
        for i in sv.items_of(case_seq, session=s):
            it = s.get(MdItem, i.item_seq) if i.item_seq else None
            bk = None
            if i.book_no:
                bk = f"{i.book_no} {code_name(i.book_status, session=s) or ''}" + (f" Rev.{i.book_rev}" if i.book_rev is not None else "")
            items.append({**{k.key: getattr(i, k.key) for k in i.__mapper__.column_attrs}, "item_name": it.item_name if it else None, "book_text": bk,
                          "acted_by_nm": names.get(i.acted_by)})
        return {"head": head, "sheets": {"items": {"rows": items}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("case_seq"):
            res = self._open(ctx, int(key["case_seq"]))
            if ctx.query_from == "cases":
                return res
            res["sheets"]["cases"] = {"rows": self._case_rows(ctx, cond)}
            return res
        # 왼쪽 목록 배치라 키 없는 조회는 목록만 준다(화면 틀이 머리를 비운다). 알림 링크(`#/s/06-04?case_no=`)는 조사번호 조건으로 목록을 한 줄로 줄인다
        return {"head": None, "sheets": {"cases": {"rows": self._case_rows(ctx, cond)}, "items": {"rows": []}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        s = ctx.session
        require_func(ctx, FUNC, "추적조사 작성·조치")
        if head is None:
            raise Invalid("머리를 넣으십시오.")
        fields = {k: head.get(k) for k in ("trigger", "recv_date", "notifier_cust_cd", "notifier_text", "notice_text", "start_kind", "start_key", "from_date", "to_date",
                                         "owner_worker_seq")}
        wid = ctx.user.emp_seq
        if head.get("_state") == "A" or not head.get("case_seq"):
            need_write_plant(ctx, head.get("plant_seq"), "추적조사 저장")
            c = sv.case_create({**fields, "plant_seq": head["plant_seq"], "notice_attach_group_seq": head.get("attach_group_seq")}, session=s)
        else:
            c = sv.case_get(int(head["case_seq"]), session=s)
            need_write_plant(ctx, c.plant_seq, "추적조사 저장")
            upd = {k: v for k, v in fields.items()}
            upd["notice_attach_group_seq"] = head.get("attach_group_seq")
            sv.case_update(c.case_seq, upd, session=s)
        for r in (sheets or {}).get("items", []):
            if r.get("_state") not in ("U", "A"):
                continue
            sv.set_action(c.case_seq, int(r["line_no"]), r.get("action"), r.get("reason"), r.get("follow_no"), worker_seq=wid, session=s)
        return {"key": {"case_seq": c.case_seq}, "message": f"추적조사 {c.case_no}을(를) 저장했습니다."}

    # ---------------------------------------------------------------- 버튼
    def _case_for_action(self, ctx: ScreenContext, key, *, func_cd: str, what: str) -> TrCase:
        if not key or not key.get("case_seq"):
            raise Invalid("조사를 먼저 고르거나 저장하십시오.")
        c = sv.case_get(int(key["case_seq"]), session=ctx.session)
        need_write_plant(ctx, c.plant_seq, what)
        require_func(ctx, func_cd, what)
        return c

    def action_save_scope(self, ctx: ScreenContext, key, rows, params) -> dict:
        c = self._case_for_action(ctx, key, func_cd=FUNC, what="영향 범위 저장")
        r = sv.save_scope(c.case_seq, session=ctx.session)
        msg = f"영향 범위를 저장했습니다(행 {r['added']}개, 색인 기준 {r['as_of']:%Y-%m-%d %H:%M})." if r["as_of"] else f"영향 범위를 저장했습니다(행 {r['added']}개)."
        if r["books_flagged"]:
            msg += f" 발행된 데이터북 {r['books_flagged']}건에 '발행 뒤 원본 변경'을 표시했습니다."
        if r["warnings"]:
            msg += " 주의: " + " ".join(r["warnings"])
        return {"message": msg, "result": {"added": r["added"], "units": r["units"]}, "open": {"program_id": PID, "key": {"case_seq": c.case_seq}}}

    def action_recalc(self, ctx: ScreenContext, key, rows, params) -> dict:
        c = self._case_for_action(ctx, key, func_cd=FUNC, what="다시 계산")
        r = sv.recalc(c.case_seq, session=ctx.session)
        return {"message": f"다시 계산했습니다. 늘어난 행 {r['added']}개.", "result": {"added": r["added"]}, "open": {"program_id": PID, "key": {"case_seq": c.case_seq}}}

    def action_bulk(self, ctx: ScreenContext, key, rows, params) -> dict:
        c = self._case_for_action(ctx, key, func_cd=FUNC, what="조치 일괄")
        lines = [int(r["line_no"]) for r in rows if r.get("line_no")]
        n = sv.set_actions(c.case_seq, lines, params.get("action"), params.get("reason"), params.get("follow_no"), worker_seq=ctx.user.emp_seq, session=ctx.session)
        return {"message": f"{n}개 행의 조치를 정했습니다.", "open": {"program_id": PID, "key": {"case_seq": c.case_seq}}}

    def action_close(self, ctx: ScreenContext, key, rows, params) -> dict:
        c = self._case_for_action(ctx, key, func_cd=FUNC_CLOSE, what="종결")
        sv.close(c.case_seq, params.get("conclusion"), user_seq=ctx.user.user_seq, session=ctx.session)
        return {"message": f"{c.case_no}을(를) 종결했습니다.", "open": {"program_id": PID, "key": {"case_seq": c.case_seq}}}

    def action_reopen(self, ctx: ScreenContext, key, rows, params) -> dict:
        c = self._case_for_action(ctx, key, func_cd=FUNC_CLOSE, what="재개")
        sv.reopen(c.case_seq, params.get("reason"), session=ctx.session)
        return {"message": f"{c.case_no}을(를) 다시 열었습니다.", "open": {"program_id": PID, "key": {"case_seq": c.case_seq}}}

    # ---------------------------------------------------------------- Jump
    def jump_to_forward(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        if not h.get("start_key"):
            raise Invalid("조사를 먼저 고르십시오.")
        return {"cond": {"plant_seq": h.get("plant_seq"), "start_kind": h.get("start_kind"), "start_value": h["start_key"], "date_from": h.get("from_date"),
                         "date_to": h.get("to_date")}}

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        if not h.get("case_seq"):
            raise Invalid("저장한 조사를 먼저 고르십시오.")
        return {"cond": {"src": "추적조사", "case_seq": h["case_seq"], "plant_seq": h.get("plant_seq")}}

    def jump_to_ncr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"cond": {"ncr_no": r.get("follow_no")} if r.get("follow_no") else {}}

    def jump_to_req(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"cond": {"unit_no": r.get("unit_no")} if r.get("unit_no") else {}}
