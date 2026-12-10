"""06-08 데이터북조립 (MES 06 5.8절, 6.5·6.6절, 7.8~7.14절, 8.1~8.3절).

- 처리 화면. 머리 하나(데이터북 한 건) + 탭 [목차·수록]·[점검]·[발행 이력]·[제출 기록]·[이력]. 호기 하나에 데이터북 하나다.
  조회조건(공장★·데이터북번호·프로젝트·호기·상태)에 맞는 첫 한 건을 연다(규격 2.0절). 데이터북이 없는 호기를 조건으로 열면 머리에 호기만 채워 보이고 [저장]이 만든다(= [신규]).
- 탭 [목차·수록]: 왼쪽 목차 시트(`secs`, 행을 누르면 그 목차의 수록 항목), 오른쪽 수록 항목 시트(`items`). 탭 [점검]: 왼쪽 점검 실행(`chk_runs`), 오른쪽 그 실행의 결과(`chk_items`).
- 처리 버튼은 서비스(`book_services`·`collect`·`check_services`·`issue_services`)를 부른다. 기능: `DB.ASSEMBLE`(모으기·항목 추가·제외·해당없음), `DB.CHECK`(점검),
  `DB.ISSUE`(발행·개정 시작·개정 발행·개정 취소·템플릿 바꾸기·무효), `DB.SUBMIT`(제출 기록·반출). 상태 `발행`·`무효`에서는 목차·수록을 바꾸는 처리가 거절된다(409).
- **서버가 막는 것**: 기능 권한, 데이터북의 공장이 쓰기 공장, 데이터북 등급이 열람 상한 이하, 행 키(수록 항목·제출 기록)가 이 데이터북의 것(`doc_book`·`item_of_book`·`submit_of_book`).
- [발행]은 점검에 막음이 있으면 거절 결과를 돌려주고(점검 기록은 남는다), 경고가 있으면 "확인" 체크를 받는다(`ack`). 개정 중이면 같은 [발행]이 [개정 발행]이다(사유★).
- [항목 추가]의 파일: 이 화면의 첨부파일관리 탭(`attach_source` = `db_book_item`)으로 올린 묶음을 `attach_group_seq`로 넘긴다. 또는 `ref_kind`·`ref_no`로 다른 문서의 기록을 고른다.
- 파일 열기·목차 PDF·반출은 `print_api`의 주소로 간다(`open_url`).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...sy.attach_services import attach_list
from ...sy.services import code, code_name
from ...wo.models import WoPlan
from .. import book_services as bs
from .. import issue_services as iss
from ..check_services import run_check
from ..collect import collect_book
from ..common import (ASSEMBLE_FUNC, CHECK_FUNC, ISSUE_FUNC, SUBMIT_FUNC, OPEN_STATES, item_of_book, secs_of, state, used_items)
from ..models import (DbBook, DbBookHist, DbBookItem, DbCheckItem, DbCheckRun, DbIssue, DbSubmit)
from ._common import cond_plant, doc_book, dt_text, fe, need_func_ctx, need_grade, need_read_plant, plant_cond, submit_of_book, user_labels

PID = "06-08"
API = "/api/v1/mes/db/books"

HEAD_FIELDS = [
    F("book_seq", "데이터북", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("book_no", "데이터북번호", readonly=True),
    F("unit_no", "호기번호", required=True, key_edit=True),
    F("unit_name", "호기품명", readonly=True, width=2),
    F("pjt_no", "프로젝트번호", readonly=True),
    F("pjt_name", "프로젝트명", readonly=True, width=2),
    F("cust_name", "매출처명", readonly=True),
    F("tmpl_cd", "템플릿", key_edit=True),
    F("tmpl_text", "템플릿·Rev", readonly=True),
    F("status", "상태", "code", major="6510", readonly=True),
    F("cur_rev", "현재 Rev", "int", readonly=True),
    F("deliv_plan_date", "납품예정일", "date", readonly=True),
    F("base_date", "데이터북 기준일", "date"),
    F("sec_grade", "등급", "code", major="1511", readonly=True),
    F("last_check_text", "마지막 점검", readonly=True, width=2),
    F("block_cnt", "막음", "int", readonly=True),
    F("warn_cnt", "경고", "int", readonly=True),
    F("changed_after_issue", "발행 뒤 원본 변경", "check", readonly=True),
    F("change_note", "변경 내용", readonly=True, width=3),
    F("remark", "비고", width=3),
    F("attach_group_seq", "첨부", "int", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
SEC_COLS = [
    F("book_seq", "데이터북", "int", hidden=True),
    F("sec_no", "순번", readonly=True, width=50),
    F("sec_name", "목차 항목", readonly=True, width=260),
    F("req_kind", "요구", "code", major="6511", readonly=True, width=80),
    F("fill_status", "수록 상태", "code", major="6512", readonly=True, width=80),
    F("item_cnt", "수록 수", "int", readonly=True, width=60),
    F("na_reason", "해당없음 사유", readonly=True, width=180),
    F("last_collect_at", "마지막 수집일", "datetime", readonly=True, width=130),
]
ITEM_COLS = [
    F("bitem_seq", "수록 항목", "int", hidden=True),
    F("sec_no", "목차 순번", readonly=True, width=60),
    F("line_no", "항목 순번", "int", readonly=True, width=60),
    F("title", "제목", readonly=True, width=240),
    F("src_no", "원천번호", readonly=True, width=120),
    F("src_kind", "수집원천", "code", major="6513", readonly=True, width=110),
    F("plan_text", "생산계획·품목", readonly=True, width=120),
    F("file_cnt", "파일 수", "int", readonly=True, width=60),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("item_status", "수록항목상태", "code", major="6521", readonly=True, width=90),
    F("add_kind", "넣은 방식", readonly=True, width=70),
    F("added_by_nm", "넣은 사람", readonly=True, width=80),
    F("added_at", "넣은 일", "datetime", readonly=True, width=130),
]
RUN_COLS = [
    F("book_seq", "데이터북", "int", hidden=True),
    F("check_seq", "점검 실행", "int", readonly=True, width=70),
    F("run_at", "일시", "datetime", readonly=True, width=130),
    F("run_kind", "구분", "code", major="6516", readonly=True, width=70),
    F("block_cnt", "막음", "int", readonly=True, width=50),
    F("warn_cnt", "경고", "int", readonly=True, width=50),
    F("run_by_nm", "실행한 사람", readonly=True, width=90),
]
CHK_COLS = [
    F("line_no", "행", "int", hidden=True),
    F("check_cd", "점검항목", "code", major="6514", readonly=True, width=130),
    F("result", "결과", "code", major="6515", readonly=True, width=60),
    F("target_text", "대상 번호들", readonly=True, width=260),
    F("detail", "내용", readonly=True, width=300),
    F("link_program", "바로가기", readonly=True, width=70),
]
ISSUE_COLS = [
    F("rev_no", "Rev", "int", readonly=True, width=50),
    F("issue_kind", "발행구분", "code", major="6517", readonly=True, width=80),
    F("issued_at", "발행일시", "datetime", readonly=True, width=130),
    F("issued_by_nm", "발행한 사람", readonly=True, width=90),
    F("check_seq", "근거 점검 실행", "int", readonly=True, width=90),
    F("file_cnt", "수록 파일 수", "int", readonly=True, width=80),
    F("retain_until", "보존 기한", "date", readonly=True, width=90),
    F("rev_reason", "개정 사유", readonly=True, width=240),
]
SUBMIT_COLS = [
    F("submit_seq", "제출", "int", hidden=True),
    F("submit_date", "제출일", "date", readonly=True, width=90),
    F("rev_no", "Rev", "int", readonly=True, width=50),
    F("to_kind", "제출처구분", "code", major="6518", readonly=True, width=90),
    F("to_org", "제출처", readonly=True, width=160),
    F("to_name", "받은 사람", readonly=True, width=90),
    F("method", "제출방법", "code", major="6519", readonly=True, width=80),
    F("receipt_attach_group_seq", "수령 확인", "int", readonly=True, width=70),
    F("export_cnt", "반출 파일 수", "int", readonly=True, width=80),
    F("remark", "비고", readonly=True, width=160),
]
HIST_COLS = [
    F("at", "일시", "datetime", readonly=True, width=130),
    F("event", "사건", "code", major="6520", readonly=True, width=100),
    F("rev_no", "Rev", "int", readonly=True, width=50),
    F("detail", "내용", readonly=True, width=420),
    F("by_nm", "한 사람", readonly=True, width=90),
]
RO = dict(editable=False, row_add=False, row_delete=False)


@screen(PID)
class BookScreen(Screen):
    module = "db"
    name = "데이터북조립"
    kind = "처리"
    buttons = ["new", "query", "save"]
    attach = True
    attach_source = ("db_book_item", "attach_group_seq")
    cond = [
        plant_cond(required=True),
        F("book_no", "데이터북번호"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("status", "상태", "code", major="6510"),
    ]
    head = Head(key=["book_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="secs", label="목차·수록", blocks=["items"], left=["secs"]),
        Tab(id="check", label="점검", blocks=["chk_items"], left=["chk_runs"]),
        Tab(id="issues", label="발행 이력", blocks=["issues"]),
        Tab(id="submits", label="제출 기록", blocks=["submits"]),
        Tab(id="hist", label="이력", blocks=["hist"]),
    ]
    sheets = [
        Sheet(id="secs", label="목차", key=["book_seq", "sec_no"], columns=SEC_COLS, select_query=True, **RO),
        Sheet(id="items", label="수록 항목", key=["bitem_seq"], columns=ITEM_COLS, **RO),
        Sheet(id="chk_runs", label="점검 실행", key=["book_seq", "check_seq"], columns=RUN_COLS, select_query=True, **RO),
        Sheet(id="chk_items", label="점검 결과", key=["line_no"], columns=CHK_COLS, **RO),
        Sheet(id="issues", label="발행 이력", key=["rev_no"], columns=ISSUE_COLS, **RO),
        Sheet(id="submits", label="제출 기록", key=["submit_seq"], columns=SUBMIT_COLS, **RO),
        Sheet(id="hist", label="이력", key=["at", "detail"], columns=HIST_COLS, **RO),
    ]
    actions = [
        Action(id="collect", label="자동 모으기", scope="doc", action_cd=ASSEMBLE_FUNC, ask="원천 기록에서 목차별 수록 항목을 모읍니다. 계속할까요?"),
        Action(id="add_item", label="항목 추가", scope="doc", action_cd=ASSEMBLE_FUNC,
               params=[F("sec_no", "목차 순번", required=True), F("title", "제목", required=True),
                       F("attach_group_seq", "올린 파일 묶음", "int", default="@head.attach_group_seq"),
                       F("ref_kind", "다른 문서의 기록 종류", "select", options=[{"value": "검사", "label": "검사번호"}, {"value": "부적합", "label": "부적합번호"},
                                                                         {"value": "차지", "label": "PWHT 차지번호"}]),
                       F("ref_no", "기록 번호"), F("src_no", "원천번호"), F("plan_seq", "생산계획", "int")]),
        Action(id="exclude_item", label="항목 제외", scope="rows", action_cd=ASSEMBLE_FUNC, params=[F("reason", "제외 사유", required=True)]),
        Action(id="na", label="해당없음", scope="doc", action_cd=ASSEMBLE_FUNC, params=[F("sec_no", "목차 순번", required=True), F("reason", "사유", "textarea", required=True)]),
        Action(id="check", label="점검", scope="doc", action_cd=CHECK_FUNC),
        Action(id="issue", label="발행", scope="doc", action_cd=ISSUE_FUNC,
               params=[F("rev_reason", "개정 사유(Rev.1부터★)", "textarea"), F("ack", "경고를 확인했습니다(방금 보인 경고에 한함)", "check")],
               ask="점검 후 발행합니다. 발행하면 수록 항목이 잠기고 수록 파일의 보존 기한이 늘어납니다."),
        Action(id="revise_start", label="개정 시작", scope="doc", action_cd=ISSUE_FUNC, params=[F("reason", "개정 사유", "textarea", required=True)]),
        Action(id="revise_cancel", label="개정 취소", scope="doc", action_cd=ISSUE_FUNC, ask="개정을 취소하고 발행 상태로 돌아갑니다. 계속할까요?"),
        Action(id="change_tmpl", label="템플릿 바꾸기", scope="doc", action_cd=ISSUE_FUNC, params=[F("tmpl_cd", "템플릿 코드", required=True)],
               ask="발행한 적이 없을 때만 됩니다. 목차를 새 Rev로 다시 복사합니다."),
        Action(id="void", label="무효", scope="doc", action_cd=ISSUE_FUNC, params=[F("reason", "무효 사유", required=True)],
               ask="무효로 두면 열람만 됩니다. 발행한 적이 없을 때만 됩니다."),
        Action(id="print", label="목차 출력", scope="doc", need="read"),
        Action(id="print_rev", label="그 Rev 목차 출력", scope="rows", need="read"),
        Action(id="submit", label="제출 기록", scope="doc", action_cd=SUBMIT_FUNC,
               params=[F("rev_no", "Rev", "int", required=True), F("submit_date", "제출일", "date", required=True, default="today"),
                       F("to_kind", "제출처구분", "code", major="6518", required=True), F("to_org", "제출처", required=True), F("to_name", "받은 사람"),
                       F("method", "제출방법", "code", major="6519", required=True),
                       F("receipt_attach_group_seq", "수령 확인 파일 묶음", "int", default="@head.attach_group_seq"), F("remark", "비고")]),
        Action(id="export", label="반출", scope="rows", action_cd=SUBMIT_FUNC, params=[F("reason", "반출 사유")],
               ask="고른 제출 기록의 Rev 수록 파일을 제출용(워터마크 사본)으로 내보냅니다. 통제기술 파일은 빠집니다."),
        Action(id="view", label="보기", scope="rows", need="read", params=[F("serl", "파일 순번", "int")]),
    ]
    jumps = [Jump(id="to_status", label="데이터북현황", target="06-09", **{"from": "head"}),
             Jump(id="to_backward", label="역추적", target="06-02", **{"from": "head"}),
             Jump(id="to_unit", label="호기별제작진행", target="06-14", **{"from": "head"})]

    # ================================================================ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        key = key or {}
        if key.get("book_seq"):
            b = s.get(DbBook, int(key["book_seq"]))
            if b is None:
                raise NotFound("데이터북이 없습니다. 다시 조회하십시오.")
            need_read_plant(ctx, b.plant_seq)
            if ctx.query_from == "secs":  # 목차 행을 골랐다: 그 목차의 수록 항목만 바꾼다
                return {"head": self._head(s, b), "sheets": {"items": {"rows": self._items(s, b, key.get("sec_no"))}}}
            if ctx.query_from == "chk_runs":
                run = s.get(DbCheckRun, int(key["check_seq"])) if key.get("check_seq") else None
                if run is None or run.book_seq != b.book_seq:  # 점검 실행 키가 이 데이터북의 것인지 대조
                    raise NotFound("점검 실행이 없습니다. 다시 조회하십시오.")
                return {"head": self._head(s, b), "sheets": {"chk_items": {"rows": self._chk_items(s, run.check_seq)}}}
            return self._open(s, b)
        plant = cond_plant(ctx, cond)
        q = select(DbBook).where(DbBook.plant_seq == plant)
        if cond.get("book_no"):
            q = q.where(DbBook.book_no.contains(cond["book_no"].strip()))
        if cond.get("pjt_no"):
            q = q.where(DbBook.pjt_no == cond["pjt_no"].strip())
        if cond.get("unit_no"):
            q = q.where(DbBook.unit_no == cond["unit_no"].strip())
        if cond.get("status"):
            q = q.where(DbBook.status == cond["status"])
        b = s.scalars(q.order_by(DbBook.book_no)).first()
        if b is not None:
            return self._open(s, b)
        if cond.get("unit_no"):  # 데이터북이 없는 호기: 호기만 채워 보인다([저장]이 만든다)
            plans = list(s.scalars(select(WoPlan).where(WoPlan.plant_seq == plant, WoPlan.unit_no == cond["unit_no"].strip()).order_by(WoPlan.plan_seq)))
            if plans:
                p = max(plans, key=lambda x: (x.last_recv_at, x.plan_seq))
                h = {f.name: None for f in HEAD_FIELDS}
                h.update(plant_seq=plant, unit_no=p.unit_no, unit_name=p.unit_name, pjt_no=p.pjt_no, pjt_name=p.pjt_name, cust_name=p.cust_name,
                         deliv_plan_date=p.unit_due_date, sec_grade=p.sec_grade)
                return {"head": h, "sheets": {n: {"rows": []} for n in ("secs", "items", "chk_runs", "chk_items", "issues", "submits", "hist")}}
        return {"head": None, "sheets": {}}

    def _head(self, s, b: DbBook) -> dict:
        from ..models import DbTmpl

        t = s.get(DbTmpl, b.tmpl_seq)
        run = s.get(DbCheckRun, b.last_check_seq) if b.last_check_seq else None
        h = {f.name: getattr(b, f.name, None) for f in HEAD_FIELDS}
        h.update(tmpl_cd=t.tmpl_cd if t else None, tmpl_text=f"{t.tmpl_cd} Rev.{t.rev_no}" if t else None, attach_group_seq=None,
                 last_check_text=(f"{dt_text(run.run_at)} 막음 {run.block_cnt}·경고 {run.warn_cnt}" if run else None))
        return h

    def _items(self, s, b: DbBook, sec_no: str | None) -> list[dict]:
        q = select(DbBookItem).where(DbBookItem.book_seq == b.book_seq)
        if sec_no:
            q = q.where(DbBookItem.sec_no == sec_no)
        its = list(s.scalars(q.order_by(DbBookItem.sec_no, DbBookItem.line_no, DbBookItem.bitem_seq)))
        who = user_labels(s, {i.added_by for i in its})
        plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plan_seq.in_({i.plan_seq for i in its if i.plan_seq} or [-1])))}
        out = []
        for i in its:
            d = {c.name: getattr(i, c.name, None) for c in ITEM_COLS if c.name not in ("plan_text", "added_by_nm")}
            p = plans.get(i.plan_seq)
            d.update(plan_text=p.erp_plan_no if p else None, added_by_nm=who.get(i.added_by))
            out.append(d)
        return out

    def _chk_items(self, s, check_seq: int) -> list[dict]:
        return [{c.name: getattr(i, c.name, None) for c in CHK_COLS} for i in s.scalars(select(DbCheckItem).where(DbCheckItem.check_seq == check_seq)
                                                                                         .order_by(DbCheckItem.line_no))]

    def _open(self, s, b: DbBook) -> dict:
        secs = [{c.name: getattr(x, c.name, None) for c in SEC_COLS} for x in secs_of(s, b.book_seq)]
        runs = list(s.scalars(select(DbCheckRun).where(DbCheckRun.book_seq == b.book_seq).order_by(DbCheckRun.check_seq.desc())))
        who = user_labels(s, {r.run_by for r in runs} | {i.issued_by for i in s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq))})
        run_rows = [{**{c.name: getattr(r, c.name, None) for c in RUN_COLS if c.name != "run_by_nm"}, "run_by_nm": who.get(r.run_by)} for r in runs]
        last = s.get(DbCheckRun, b.last_check_seq) if b.last_check_seq else (runs[0] if runs else None)
        issues = list(s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq).order_by(DbIssue.rev_no.desc())))
        by_issue = {i.issue_seq: i.rev_no for i in issues}
        issue_rows = [{**{c.name: getattr(i, c.name, None) for c in ISSUE_COLS if c.name != "issued_by_nm"}, "issued_by_nm": who.get(i.issued_by)} for i in issues]
        subs = list(s.scalars(select(DbSubmit).where(DbSubmit.book_seq == b.book_seq).order_by(DbSubmit.submit_date.desc(), DbSubmit.submit_seq.desc())))
        sub_rows = [{**{c.name: getattr(x, c.name, None) for c in SUBMIT_COLS if c.name != "rev_no"}, "rev_no": by_issue.get(x.issue_seq)} for x in subs]
        hists = list(s.scalars(select(DbBookHist).where(DbBookHist.book_seq == b.book_seq).order_by(DbBookHist.hist_seq.desc()).limit(300)))
        hw = user_labels(s, {h.by_user for h in hists})
        hist_rows = [{**{c.name: getattr(h, c.name, None) for c in HIST_COLS if c.name != "by_nm"}, "by_nm": hw.get(h.by_user)} for h in hists]
        return {"head": self._head(s, b), "sheets": {"secs": {"rows": secs}, "items": {"rows": self._items(s, b, None)}, "chk_runs": {"rows": run_rows},
                                                     "chk_items": {"rows": self._chk_items(s, last.check_seq) if last else []},
                                                     "issues": {"rows": issue_rows}, "submits": {"rows": sub_rows}, "hist": {"rows": hist_rows}}}

    # ================================================================ 저장 (= 신규·머리 고치기)
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        need_func_ctx(ctx, ASSEMBLE_FUNC, "데이터북을 저장할")
        if head.get("book_seq"):
            b = doc_book(ctx, head, write=True, what="저장")
            check_updated_at(b, head.get("updated_at"))
            if state(s, b) not in OPEN_STATES:
                raise Conflict(f"상태가 '{state(s, b)}'인 데이터북은 바꿀 수 없습니다.")
            if head.get("base_date"):
                b.base_date = head["base_date"] if hasattr(head["base_date"], "year") else date.fromisoformat(str(head["base_date"])[:10])
            b.remark = (head.get("remark") or None)
            s.flush()
            return {"key": {"book_seq": b.book_seq}, "message": f"저장했습니다. {b.book_no}"}
        plant = head.get("plant_seq")
        if plant in (None, ""):
            raise Invalid("공장을 고르십시오.", [fe("head", "plant_seq", "공장이 필요합니다. 조회조건의 공장을 고른 뒤 신규를 누르십시오.")])
        from ._common import need_write_plant

        need_write_plant(ctx, int(plant), "저장")
        if not (head.get("unit_no") or "").strip():
            raise Invalid("호기번호를 넣으십시오.", [fe("head", "unit_no", "필수 항목입니다.")])
        b = bs.book_create(head["unit_no"], int(plant), tmpl_cd=head.get("tmpl_cd") or None, kind="수동", who=ctx.user, by=ctx.user.user_seq, session=s)
        b.remark = head.get("remark") or None
        return {"key": {"book_seq": b.book_seq}, "message": f"데이터북을 만들었습니다. {b.book_no} (조립중)"}

    # ================================================================ 처리 버튼
    def _doc(self, ctx: ScreenContext, key: dict | None, what: str = "처리") -> DbBook:
        return doc_book(ctx, key, write=True, what=what)

    @staticmethod
    def _done(b: DbBook, msg: str, **extra) -> dict:
        return {"message": msg, "open": {"program_id": PID, "key": {"book_seq": b.book_seq}}, **extra}

    def action_collect(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        need_func_ctx(ctx, ASSEMBLE_FUNC, "자동으로 모을")
        r = collect_book(b, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"모았습니다. 추가 {r['added']}·갱신 {r['updated']}·원천없음 {r['missing']}"
                             + (f" · 못 만든 자료 {len(r['gaps'])}건(점검에서 확인)" if r["gaps"] else ""))

    def action_add_item(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        p = params or {}
        it = bs.item_add(b, p.get("sec_no") or "", p.get("title") or "", attach_group_seq=int(p["attach_group_seq"]) if p.get("attach_group_seq") else None,
                         ref_kind=p.get("ref_kind") or None, ref_no=p.get("ref_no") or None, src_no=p.get("src_no") or None,
                         plan_seq=int(p["plan_seq"]) if p.get("plan_seq") else None, who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"수록 항목을 더했습니다. {it.sec_no} {it.title}")

    def action_exclude_item(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        if not rows:
            raise Invalid("제외할 수록 항목을 시트에서 고르십시오.")
        n = 0
        for r in rows:
            bs.item_exclude(b, r.get("bitem_seq"), (params or {}).get("reason") or "", who=ctx.user, by=ctx.user.user_seq, session=ctx.session)  # 행 키가 이 데이터북의 것인지 처리가 본다
            n += 1
        return self._done(b, f"{n}건을 제외했습니다.")

    def action_na(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        sec = bs.sec_na(b, (params or {}).get("sec_no") or "", (params or {}).get("reason") or "", who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"해당없음으로 정했습니다. {sec.sec_no} {sec.sec_name}")

    def action_check(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        need_func_ctx(ctx, CHECK_FUNC, "점검할")
        r = run_check(b, "수동", by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"점검했습니다. 막음 {r['block_cnt']}·경고 {r['warn_cnt']}·통과 {r['pass_cnt']}", result={"check_seq": r["check_seq"], "result": r["result_name"]})

    def action_issue(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        p = params or {}
        r = iss.book_issue(b, ctx.user, rev_reason=p.get("rev_reason"), ack_warnings=p.get("ack") in (True, 1, "1", "true", "Y", "y"), by=ctx.user.user_seq, session=ctx.session)
        res = {"issued": r["issued"], "blocked": r["blocked"], "need_ack": r["need_ack"], "ack_stale": r.get("ack_stale", False), "rev": r["rev"], "check_seq": r["check"]["check_seq"]}
        if r["blocked"]:
            top = [f"{i['check_name']}" for i in r["check"]["items"] if i["result_name"] == "막음"][:4]
            return self._done(b, f"발행하지 못했습니다. 점검 막음 {r['check']['block_cnt']}건: {', '.join(top)} — [점검] 탭에서 확인하십시오.", result=res)
        if r["need_ack"] and r.get("ack_stale"):  # 확인한 경고와 다르다: 새 경고를 보이고 다시 확인을 받는다(예외로 내면 방금 돈 점검 기록이 롤백된다)
            w = [f"{i['check_name']}" for i in r["warnings"]]
            return self._done(b, f"확인하신 뒤에 경고가 바뀌었습니다. 경고 {len(w)}건({', '.join(w)})을 다시 확인한 뒤 [발행]을 누르십시오.", result={**res, "ack_stale": True})
        if r["need_ack"]:
            w = [f"{i['check_name']}" for i in r["warnings"]]
            return self._done(b, f"경고 {len(w)}건({', '.join(w)})이 있습니다. 확인한 뒤 '경고를 확인했습니다'를 체크하고 다시 [발행]을 누르십시오.", result=res)
        return self._done(b, f"Rev.{r['rev']}을(를) 발행했습니다. {b.book_no}", result=res)

    def action_revise_start(self, ctx, key, rows, params) -> dict:
        b = iss.revise_start(self._doc(ctx, key), (params or {}).get("reason") or "", who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"개정을 시작했습니다. {b.book_no} (개정중)")

    def action_revise_cancel(self, ctx, key, rows, params) -> dict:
        b = iss.revise_cancel(self._doc(ctx, key), who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"개정을 취소했습니다. {b.book_no} (발행 Rev.{b.cur_rev})")

    def action_change_tmpl(self, ctx, key, rows, params) -> dict:
        b = bs.book_change_template(self._doc(ctx, key), (params or {}).get("tmpl_cd") or "", who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"템플릿을 바꿨습니다. {b.book_no}")

    def action_void(self, ctx, key, rows, params) -> dict:
        b = bs.book_void(self._doc(ctx, key), (params or {}).get("reason") or "", who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"무효로 두었습니다. {b.book_no}")

    def action_print(self, ctx, key, rows, params) -> dict:
        b = doc_book(ctx, key, write=False)
        return {"message": "목차 출력을 엽니다.", "open_url": f"{API}/{b.book_seq}/toc.pdf"}

    def action_print_rev(self, ctx, key, rows, params) -> dict:
        b = doc_book(ctx, key, write=False)
        rev = (rows or [{}])[0].get("rev_no")
        if rev in (None, ""):
            raise Invalid("목차를 출력할 Rev를 [발행 이력]에서 고르십시오.")
        if ctx.session.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == int(rev))).first() is None:  # 이 데이터북의 Rev인지 대조
            raise NotFound("그 Rev는 발행한 적이 없습니다.")
        return {"message": f"Rev.{rev} 목차 출력을 엽니다.", "open_url": f"{API}/{b.book_seq}/toc.pdf?rev={int(rev)}"}

    def action_submit(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        p = params or {}
        d = p.get("submit_date")
        d = d if isinstance(d, date) or d is None else date.fromisoformat(str(d)[:10])
        sub = iss.submit_add(b, int(p["rev_no"]) if p.get("rev_no") not in (None, "") else None, submit_date=d, to_kind=p.get("to_kind"), to_org=p.get("to_org") or "",
                             method=p.get("method"), to_name=p.get("to_name"), receipt_attach_group_seq=int(p["receipt_attach_group_seq"]) if p.get("receipt_attach_group_seq") else None,
                             remark=p.get("remark"), who=ctx.user, by=ctx.user.user_seq, session=ctx.session)
        return self._done(b, f"제출을 기록했습니다. {sub.to_org}")

    def action_export(self, ctx, key, rows, params) -> dict:
        b = self._doc(ctx, key)
        need_func_ctx(ctx, SUBMIT_FUNC, "반출할")
        sub = submit_of_book(ctx.session, b.book_seq, (rows or [{}])[0].get("submit_seq"))  # 행 키가 이 데이터북의 것인지 대조
        r = iss.export_prepare(b, sub.submit_seq, ctx.user, ((params or {}).get("reason") or "").strip() or None, session=ctx.session)  # 반출 기록·zip·표는 이 POST가 만든다
        return {"message": f"제출용 반출을 준비했습니다(반출 {r['exported']}개, 제외 {r['denied']}개). 내려받기는 5분 안에 한 번만 됩니다.",
                "open_url": f"{API}/{b.book_seq}/submits/{sub.submit_seq}/export.zip?ticket={r['ticket']}"}

    def action_view(self, ctx, key, rows, params) -> dict:
        b = doc_book(ctx, key, write=False)
        it = item_of_book(ctx.session, b.book_seq, (rows or [{}])[0].get("bitem_seq"))  # 행 키가 이 데이터북의 것인지 대조
        files = attach_list(it.attach_group_seq, session=ctx.session)
        if not files:
            raise NotFound("이 수록 항목에는 아직 파일이 없습니다.")
        serl = int((params or {}).get("serl") or files[0]["serl"])
        if serl not in {f["serl"] for f in files}:
            raise NotFound("그 파일이 없습니다.")
        return {"message": "파일을 엽니다(01 열람 통제).", "open_url": f"{API}/{b.book_seq}/items/{it.bitem_seq}/files/{serl}"}

    # ================================================================ Jump (머리 → 다른 화면)
    def _unit(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        if not h.get("unit_no") or not h.get("plant_seq"):
            raise Invalid("데이터북(호기)을 먼저 고르십시오.")
        need_read_plant(ctx, int(h["plant_seq"]))
        return h

    def jump_to_status(self, ctx, rows) -> dict:
        h = self._unit(ctx, rows)
        return {"program_id": "06-09", "cond": {"plant_seq": h["plant_seq"], "unit_no": h["unit_no"]}}

    def jump_to_backward(self, ctx, rows) -> dict:
        h = self._unit(ctx, rows)
        return {"program_id": "06-02", "cond": {"plant_seq": h["plant_seq"], "target_kind": "호기", "target_key": h["unit_no"]}}

    def jump_to_unit(self, ctx, rows) -> dict:
        h = self._unit(ctx, rows)
        return {"program_id": "06-14", "cond": {"plant_seq": h["plant_seq"], "pjt_no": h.get("pjt_no"), "unit_no": h["unit_no"]}}
