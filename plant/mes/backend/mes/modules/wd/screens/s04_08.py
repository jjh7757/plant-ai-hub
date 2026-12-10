"""04-08 용접재료불출반납 (MES 04 5.16절, 6.4절 `wd_cons_issue`, 7.7절, 8.1·8.2절). 폴더 `[MES] 자재식별`.

- 처리 화면. 위 시트 = 용접재료 식별표(03 `mt_idtag` 중 품목이 04-07 기준에 있는 것), 아래 시트 = 불출 대장. 위 시트의 행을 고르면
  그 식별표의 불출 대장만 다시 읽는다(`select_query`, 응답에 아래 시트만 온다).
- 버튼 [불출] [반납] [폐기] [한도 연장]은 P04-06과 같은 처리(`cons_services`)를 부른다. 기능 `WD.CONS.ISSUE`(`FOREMAN`은 자기가 반장인 작업반의
  작업지시·불출만. 서버가 막는다). 쓰기 화면 권한은 폴더 `[MES] 자재식별`의 값에 화면 예외(`WELDENG` RW)를 더한 것이다(8.1절).
- [불출]은 위 시트의 식별표 행, [반납]·[폐기]·[한도 연장]은 아래 시트의 불출 행을 고른 뒤 누른다.
- 조회조건: 공장★, 불출일(기간, 기본 오늘), 작업반, 용접사, 작업지시번호, 재료 분류, LotNo, 식별표 번호, 상태(`4512`).
  불출일은 아래 시트의 거름이고, 아직 열려 있는(`사용중`·`한도초과`) 불출은 기간과 상관없이 보인다(반납 누락을 정리할 수 있게. 12절).
  위 시트는 재료 분류·LotNo·식별표 번호로 거르고, 작업반·용접사·작업지시번호·상태를 주면 그 조건의 불출이 있는 식별표만 남긴다.
- Jump [자재식별표](03-07), [용접재료건조기록](04-09).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, or_, select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ...mt.models import MtIdtag
from ...sy import services as _sy
from ...wo.models import WoWorkorder
from ...wo.services import wo_get
from .. import cons_services as cs
from ..models import WdConsIssue, WdConsumable, WdWelder
from ._cons_common import crew_scope, day_range, need_crew, need_read_plant, need_write_plant, plant_cond, to_date, who

PID = "04-08"
FUNC = "WD.CONS.ISSUE"
MAX_TAGS = 300

TAG_COLS = [
    F("tag_seq", "식별표", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("tag_no", "식별표 번호", readonly=True, width=120),
    F("item_name", "품명", readonly=True, width=130),
    F("aws_class", "재료 분류", readonly=True, width=90),
    F("dia_mm", "지름", "rate", readonly=True, width=60),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호(제조 Lot)", readonly=True, width=120),
    F("pjt_unit", "프로젝트·호기", readonly=True, width=140),
    F("qty", "식별표 수량", "qty", readonly=True, width=90),
    F("in_use_qty", "불출 중", "qty", readonly=True, width=80),
    F("returned_total", "반납 누계", "qty", readonly=True, width=80),
    F("scrapped_total", "폐기 누계", "qty", readonly=True, width=80),
    F("avail_qty", "불출 가능 수량", "qty", readonly=True, width=100),
    F("dry_text", "건조 상태", readonly=True, width=230),
    F("status", "식별표 상태", "code", major="3511", readonly=True, width=90),
    F("block_text", "불출 막힘 사유", readonly=True, width=240),
]
ISSUE_COLS = [
    F("issue_seq", "불출", "int", hidden=True),
    F("tag_seq", "식별표", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("issued_at", "불출 시각", "datetime", readonly=True, width=140),
    F("tag_no", "식별표 번호", readonly=True, width=120),
    F("welder_text", "용접사(스탬프·성명)", readonly=True, width=130),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("qty_issued", "수량", "qty", readonly=True, width=80),
    F("container_no", "휴대 건조통", readonly=True, width=90),
    F("limit_at", "노출 한도 시각", "datetime", readonly=True, width=140),
    F("limit_min", "한도까지(분)", "int", readonly=True, width=90),
    F("issued_by_nm", "불출한 사람", readonly=True, width=90),
    F("self_issue", "본인 불출", "check", readonly=True, width=70),
    F("term_no", "단말", readonly=True, width=100),
    F("returned_at", "반납 시각", "datetime", readonly=True, width=140),
    F("qty_returned", "반납 수량", "qty", readonly=True, width=80),
    F("qty_scrapped", "폐기 수량", "qty", readonly=True, width=80),
    F("usage_qty", "사용량", "qty", readonly=True, width=80),
    F("redry_needed", "재건조 표시", "check", readonly=True, width=80),
    F("status", "상태", "code", major="4512", readonly=True, width=80),
    F("pass_count", "저장된 패스 수", "int", readonly=True, width=90),
    F("scrap_reason", "폐기 사유", readonly=True, width=160),
]


def _tag_rows(s, tags: list[MtIdtag]) -> list[dict]:
    rows = []
    for t in tags:
        v = cs.tag_view(s, t)
        v["pjt_unit"] = " · ".join(x for x in (t.pjt_no, t.unit_no) if x) or None
        v["block_text"] = " / ".join(v["reasons"]) if v["reasons"] else None
        rows.append(v)
    return rows


def _issue_rows(s, issues: list[WdConsIssue], now: datetime) -> list[dict]:
    rows = cs.issue_rows(s, issues, now)
    for r in rows:
        r["welder_text"] = f"{r['stamp_no'] or ''} {r['worker_name'] or ''}".strip()
    return rows


@screen(PID)
class ConsIssueScreen(Screen):
    module = "wd"
    name = "용접재료불출반납"
    kind = "처리"
    cond = [
        plant_cond(required=True),
        F("issued_from", "불출일(부터)", "date", default="today"),
        F("issued_to", "불출일(까지)", "date", default="today"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("worker_seq", "용접사", "help", help="worker"),
        F("erp_wo_no", "작업지시번호"),
        F("aws_class", "재료 분류"),
        F("lot_no", "LotNo"),
        F("tag_no", "식별표 번호"),
        F("status", "상태", "code", major="4512"),
    ]
    sheets = [
        Sheet(id="tags", label="용접재료 식별표", key=["tag_seq"], columns=TAG_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="issues", label="불출 대장", key=["issue_seq"], columns=ISSUE_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="issue", label="불출", need="rw", scope="rows", action_cd=FUNC, params=[
            F("worker_seq", "받는 용접사", "help", help="worker", required=True),
            F("erp_wo_no", "작업지시번호", required=True),
            F("qty", "수량", "qty", required=True),
            F("container_no", "휴대 건조통 번호"),
        ]),
        Action(id="return", label="반납", need="rw", scope="rows", action_cd=FUNC, params=[
            F("qty_returned", "반납 수량", "qty", required=True),
            F("qty_scrapped", "폐기 수량", "qty"),
            F("redry_needed", "재건조 필요", "check", default=True),
            F("remark", "메모(폐기 사유)"),
        ]),
        Action(id="scrap", label="폐기", need="rw", scope="rows", action_cd=FUNC, ask="이 불출을 폐기하시겠습니까?", params=[
            F("qty_scrapped", "폐기 수량(비우면 전부)", "qty"),
            F("reason", "폐기 사유", required=True),
        ]),
        Action(id="extend", label="한도 연장", need="rw", scope="rows", action_cd=FUNC, params=[
            F("reason", "사유(재건조 뒤)", required=True),
        ]),
    ]
    jumps = [
        Jump(id="to_tag", label="자재식별표", target="03-07", from_="tags"),
        Jump(id="to_dry", label="용접재료건조기록", target="04-09", from_="tags"),
    ]

    # ---------- 조회 ----------
    def _issue_query(self, ctx: ScreenContext, cond: dict, tag_seq: int | None = None):
        s = ctx.session
        plant = cond["plant_seq"]
        t1, t2 = day_range(to_date(cond.get("issued_from")), to_date(cond.get("issued_to")))
        open_codes = [_sy.code("4512", n, session=s) for n in cs.OPEN_STATUS]
        q = select(WdConsIssue).where(WdConsIssue.plant_seq == plant)
        span = []
        if t1:
            span.append(WdConsIssue.issued_at >= t1)
        if t2:
            span.append(WdConsIssue.issued_at < t2)
        if span:
            q = q.where(or_(WdConsIssue.status.in_(open_codes), and_(*span)))
        if tag_seq:
            q = q.where(WdConsIssue.tag_seq == tag_seq)
        if cond.get("crew_seq"):
            q = q.where(WdConsIssue.crew_seq == cond["crew_seq"])
        if cond.get("worker_seq"):
            q = q.where(WdConsIssue.welder_seq.in_(select(WdWelder.welder_seq).where(WdWelder.worker_seq == cond["worker_seq"])))
        if cond.get("erp_wo_no"):
            q = q.where(WdConsIssue.wo_seq.in_(select(WoWorkorder.wo_seq).where(
                WoWorkorder.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))))
        if cond.get("aws_class"):
            q = q.where(WdConsIssue.cons_seq.in_(select(WdConsumable.cons_seq).where(
                WdConsumable.aws_class.contains(str(cond["aws_class"]).strip()))))
        if cond.get("lot_no"):
            q = q.where(WdConsIssue.tag_seq.in_(select(MtIdtag.tag_seq).where(MtIdtag.lot_no.contains(str(cond["lot_no"]).strip()))))
        if cond.get("tag_no"):
            q = q.where(WdConsIssue.tag_seq.in_(select(MtIdtag.tag_seq).where(MtIdtag.tag_no.contains(str(cond["tag_no"]).strip()))))
        scope = crew_scope(ctx)
        issues = list(s.scalars(q.order_by(WdConsIssue.issued_at.desc(), WdConsIssue.issue_seq.desc())))
        if cond.get("status"):  # 상태는 한도초과를 시각으로 읽은 값으로 거른다
            now = clock.now()
            want = _sy.code_name(cond["status"], session=s)
            issues = [i for i in issues if cs.effective_status(s, i, now) == want]
        return issues, scope

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        now = clock.now()
        if key and key.get("tag_seq") and ctx.query_from == "tags":
            t = s.get(MtIdtag, int(key["tag_seq"]))
            if t is None or t.plant_seq != plant:
                raise Invalid("없는 식별표입니다. 다시 조회하십시오.")
            issues, _ = self._issue_query(ctx, cond, t.tag_seq)
            return {"head": None, "sheets": {"issues": {"rows": _issue_rows(s, issues, now)}}}
        issues, _ = self._issue_query(ctx, cond)
        q = (select(MtIdtag).join(WdConsumable, WdConsumable.item_seq == MtIdtag.item_seq)
             .where(MtIdtag.plant_seq == plant, MtIdtag.status != _sy.code("3511", "무효", session=s)))
        if cond.get("aws_class"):
            q = q.where(WdConsumable.aws_class.contains(str(cond["aws_class"]).strip()))
        if cond.get("lot_no"):
            q = q.where(MtIdtag.lot_no.contains(str(cond["lot_no"]).strip()))
        if cond.get("tag_no"):
            q = q.where(MtIdtag.tag_no.contains(str(cond["tag_no"]).strip()))
        if any(cond.get(k) for k in ("crew_seq", "worker_seq", "erp_wo_no", "status")):
            q = q.where(MtIdtag.tag_seq.in_({i.tag_seq for i in issues} or {-1}))
        tags = list(s.scalars(q.order_by(MtIdtag.tag_no.desc()).limit(MAX_TAGS)))
        return {"head": None, "sheets": {"tags": {"rows": _tag_rows(s, tags)}, "issues": {"rows": _issue_rows(s, issues, now)}}}

    # ---------- 처리 ----------
    def _tag_row(self, ctx: ScreenContext, rows: list[dict]) -> MtIdtag:
        if not rows or not rows[0].get("tag_seq"):
            raise Invalid("위 시트에서 식별표를 고르십시오.")
        t = ctx.session.get(MtIdtag, int(rows[0]["tag_seq"]))
        if t is None:
            raise Invalid("없는 식별표입니다. 다시 조회하십시오.")
        need_write_plant(ctx, t.plant_seq, "불출")
        return t

    def _issue_row(self, ctx: ScreenContext, rows: list[dict], what: str) -> WdConsIssue:
        if not rows or not rows[0].get("issue_seq"):
            raise Invalid("아래 시트에서 불출 행을 고르십시오.")
        i = ctx.session.get(WdConsIssue, int(rows[0]["issue_seq"]))
        if i is None:
            raise Invalid("없는 불출입니다. 다시 조회하십시오.")
        need_write_plant(ctx, i.plant_seq, what)
        need_crew(ctx, i.crew_seq, what)
        return i

    def action_issue(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t = self._tag_row(ctx, rows)
        wo = wo_get(str(params["erp_wo_no"]).strip(), session=s)
        if wo is None:
            raise Invalid("없는 작업지시번호입니다.")
        need_crew(ctx, wo.get("crew_seq"), "불출")
        row = cs.cons_issue(t.tag_seq, int(params["worker_seq"]), wo["wo_seq"], params["qty"], container_no=params.get("container_no"),
                            by_worker=who(ctx), session=s)
        lim = f", 노출 한도 {row.limit_at:%m-%d %H:%M}" if row.limit_at else ""
        return {"message": f"{t.tag_no}에서 {params['qty']} {t.unit_cd} 불출했습니다{lim}.", "result": {"issue_seq": row.issue_seq}}

    def action_return(self, ctx: ScreenContext, key, rows, params) -> dict:
        i = self._issue_row(ctx, rows, "반납")
        r = cs.cons_return(i.issue_seq, params["qty_returned"], params.get("qty_scrapped") or 0, redry_needed=params.get("redry_needed"),
                           reason=params.get("remark"), remark=params.get("remark"), by_worker=who(ctx), session=ctx.session)
        return {"message": f"반납했습니다(반납 {r.qty_returned}, 폐기 {r.qty_scrapped}).", "result": {"issue_seq": r.issue_seq}}

    def action_scrap(self, ctx: ScreenContext, key, rows, params) -> dict:
        i = self._issue_row(ctx, rows, "폐기")
        r = cs.cons_scrap(i.issue_seq, params.get("qty_scrapped"), reason=params["reason"], by_worker=who(ctx), session=ctx.session)
        return {"message": f"폐기했습니다({r.qty_scrapped}).", "result": {"issue_seq": r.issue_seq}}

    def action_extend(self, ctx: ScreenContext, key, rows, params) -> dict:
        i = self._issue_row(ctx, rows, "한도 연장")
        r = cs.cons_extend_limit(i.issue_seq, params["reason"], by_worker=who(ctx), session=ctx.session)
        return {"message": f"노출 한도를 {r.limit_at:%m-%d %H:%M}으로 연장했습니다.", "result": {"issue_seq": r.issue_seq}}

    # ---------- Jump ----------
    def jump_to_tag(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("tag_seq"):
            raise Invalid("식별표를 고르십시오.")
        return {"program_id": "03-07", "key": {"tag_seq": rows[0]["tag_seq"]}}

    def jump_to_dry(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        cond = {k: r.get(k) for k in ("plant_seq", "tag_no") if r.get(k)}
        return {"program_id": "04-09", "cond": cond}
