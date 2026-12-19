"""P04-06 용접재료 불출·반납 POP API (MES 04 5.6절, 7.7절, 9.2절 `/api/v1/pop/wd/cons/…`).

| 주소 (`/api/v1/pop/wd`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET cons/tag?code=` | — (조회) | 식별표 번호(QR이 읽은 글) | 식별표 `{tag_seq, tag_no, item_name, aws_class, dia_mm, lot_no, heat_no, status_name, dry_text, avail_qty, ok, reasons, …}` (`cons_services.tag_view`) |
| `GET cons/options` | — | — | `{welders: [{worker_seq, stamp_no, worker_name}], work_orders: [{wo_seq, erp_wo_no, item_name, pjt_no, unit_no, status_name}]}` 이 작업반 명단의 등록 용접사와 같은 작업반의 배분·진행 작업지시 |
| `GET cons/issues?open=` | — | `open` 참이면 `사용중`·`한도초과`(기간 무관), 아니면 오늘 이 작업반 불출 전부 | `{rows: [불출 …], day}` 탭 [반납]·[이 작업반]. 행의 `limit_min` = 한도까지 남은 분 |
| `POST cons/issues` | `WD.CONS.ISSUE` | `{tag_seq, worker_seq, wo_seq, qty, container_no?}` | `{issue: {…}, message}` 불출 |
| `POST cons/issues/{불출}/return` | `WD.CONS.ISSUE` | `{qty_returned, qty_scrapped?, redry_needed?, remark?}` | `{issue, message}` 반납 |
| `POST cons/issues/{불출}/scrap` | `WD.CONS.ISSUE` | `{qty_scrapped?, reason}` | `{issue, message}` 폐기 |
| `POST cons/dry` | `WD.CONS.DRY` | `{tag_seq, act_kind(건조·보관투입·꺼냄), oven_no, temp_c, hours?, start_at?, end_at?, qty?, oven_gauge_no?, remark?}` | `{dry_seq, warnings[], message}` 건조 기록. `건조`는 `hours`(지금까지 건조한 시간)나 `start_at`·`end_at`로 시간을 준다 |

- 단말의 공장·작업반(`ctx`)의 자료만 다룬다: 다른 공장의 식별표·불출은 403, 불출·반납·폐기는 같은 작업반만(8.2절 행 조건 `FOREMAN`은 자기 작업반).
- 불출은 받는 용접사가 이 작업반 명단(오늘)의 등록 용접사이고, 작업지시가 이 작업반의 `배분`·`진행`일 때만 받는다(5.6절). 반장이 자기에게 불출하면 `self_issue`가 켜진다.
- 열린 실적이 없어도 저장할 수 있다(자재 기록이라 03 5.2절 "패널 기록의 실적" 규칙을 따르지 않는다).
- 오류 본문은 `{code, message}`: `cons_unavailable`(409, `reasons`), `over_qty`·`invalid_qty`·`welder_invalid`·`wo_invalid`·`container_required`·`not_crew_member`·
  `wo_not_crew`·`reason_required`·`dry_condition`(422), `project_mismatch`·`already_closed`·`redry_limit`·`not_dried`·`not_in_oven`(409).
- 노출 한도: 불출 때 `limit_at` = 지금 + 재료 기준의 노출 한도. `WD.WATCH`가 넘으면 `한도초과`로 저장하고(`cons_watch`), 이 API는 시각으로 바로 읽는다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen.values import to_json_value

from ...md.models import MdItem
from ...mt.models import MtIdtag
from ...sy import services as _sy
from ...sy.pop_services import PopCtx, pop_api
from ...wo.models import WoWorkorder
from ...wo.services import wo_get
from .. import cons_services as cs
from ..models import WdConsIssue

router = APIRouter(prefix="/api/v1/pop/wd", tags=["pop-wd"])

PROGRAM = "P04-06"


def _now(ctx: PopCtx) -> datetime:
    return (ctx.now or clock.now()).replace(microsecond=0)


def _need(body: dict, name: str, label: str):
    v = body.get(name)
    if v is None or (isinstance(v, str) and not v.strip()):
        raise Invalid(f"{label}을(를) 넣으십시오.", code="missing_field", field=name)
    return v


def _int(v, label: str) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise Invalid(f"{label}이(가) 올바르지 않습니다.", code="invalid_field") from None


def _tag_of(ctx: PopCtx, tag_seq: int) -> MtIdtag:
    t = ctx.session.get(MtIdtag, tag_seq)
    if t is None:
        raise NotFound("없는 식별표입니다.")
    if t.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return t


def _issue_of(ctx: PopCtx, issue_seq: int) -> WdConsIssue:
    i = ctx.session.get(WdConsIssue, issue_seq)
    if i is None:
        raise NotFound("없는 불출입니다.")
    if i.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    if i.crew_seq != ctx.crew_seq:
        raise Forbidden("이 작업반의 불출이 아닙니다.")
    return i


def _one(ctx: PopCtx, issue: WdConsIssue) -> dict:
    return cs.issue_rows(ctx.session, [issue], _now(ctx))[0]


# ---------------------------------------------------------------- 조회


@router.get("/cons/tag", summary="용접재료 식별표 읽기(QR)")
@pop_api(program=PROGRAM)
def get_tag(ctx: PopCtx, code: str = Query(...)):
    s = ctx.session
    text = code.strip()
    t = s.scalars(select(MtIdtag).where(MtIdtag.tag_no == text)).first()
    if t is None:  # QR이 `…MI202611170005` 처럼 앞뒤 글을 달고 오는 경우
        for part in text.replace(",", " ").replace(";", " ").replace("|", " ").split():
            t = s.scalars(select(MtIdtag).where(MtIdtag.tag_no == part)).first()
            if t is not None:
                break
    if t is None:
        raise NotFound("없는 식별표입니다.")
    if t.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    if cs.cons_of_tag(s, t) is None:
        raise Invalid("용접재료 기준(04-07)에 없는 품목의 식별표입니다.", code="not_consumable")
    return to_json_value(cs.tag_view(s, t, _now(ctx)))


@router.get("/cons/options", summary="불출 받는 용접사·작업지시 후보")
@pop_api(program=PROGRAM)
def get_options(ctx: PopCtx):
    s = ctx.session
    now = _now(ctx)
    welders = cs.crew_roster_welders(s, ctx.crew_seq, now)
    codes = [_sy.code("2501", n, session=s) for n in ("배분", "진행")]
    wos = list(s.scalars(select(WoWorkorder).where(WoWorkorder.crew_seq == ctx.crew_seq, WoWorkorder.plant_seq == ctx.plant_seq,
                                                    WoWorkorder.status.in_(codes)).order_by(WoWorkorder.sort_no, WoWorkorder.wo_seq)))
    items = {i.item_seq: i.item_name for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({w.item_seq for w in wos} or {-1})))}
    return to_json_value({
        "welders": welders,
        "work_orders": [{"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "item_name": items.get(w.item_seq), "pjt_no": w.pjt_no,
                         "unit_no": w.unit_no, "status_name": _sy.code_name(w.status, session=s)} for w in wos],
    })


@router.get("/cons/issues", summary="이 작업반의 용접재료 불출")
@pop_api(program=PROGRAM)
def list_issues(ctx: PopCtx, open: bool = False):
    s = ctx.session
    now = _now(ctx)
    q = select(WdConsIssue).where(WdConsIssue.crew_seq == ctx.crew_seq, WdConsIssue.plant_seq == ctx.plant_seq)
    day = now.date()
    if open:
        q = q.where(WdConsIssue.status.in_([_sy.code("4512", n, session=s) for n in cs.OPEN_STATUS]))
    else:
        q = q.where(WdConsIssue.issued_at >= datetime.combine(day, time.min), WdConsIssue.issued_at < datetime.combine(day + timedelta(days=1), time.min))
    issues = list(s.scalars(q.order_by(WdConsIssue.issued_at.desc(), WdConsIssue.issue_seq.desc()).limit(300)))
    return to_json_value({"rows": cs.issue_rows(s, issues, now), "day": day})


# ---------------------------------------------------------------- 불출·반납·폐기


@router.post("/cons/issues", summary="용접재료 불출")
@pop_api("WD.CONS.ISSUE", program=PROGRAM, action="저장")
def post_issue(ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    now = _now(ctx)
    tag = _tag_of(ctx, _int(_need(body, "tag_seq", "식별표"), "식별표"))
    worker = _int(_need(body, "worker_seq", "받는 용접사"), "받는 용접사")
    wo_seq = _int(_need(body, "wo_seq", "작업지시"), "작업지시")
    qty = _need(body, "qty", "수량")
    if worker not in {w["worker_seq"] for w in cs.crew_roster_welders(s, ctx.crew_seq, now)}:
        raise Invalid("받는 사람이 이 작업반 명단의 등록 용접사가 아닙니다.", code="not_crew_member")
    wo = wo_get(wo_seq, session=s)
    if wo is None or wo["plant_seq"] != ctx.plant_seq:
        raise Invalid("없는 작업지시입니다.", code="wo_invalid")
    if wo.get("crew_seq") != ctx.crew_seq:
        raise Invalid("이 작업반에 배분된 작업지시가 아닙니다.", code="wo_not_crew")
    if wo.get("status_name") not in ("배분", "진행"):
        raise Invalid(f"배분·진행 중인 작업지시에만 불출할 수 있습니다(지금 {wo.get('status_name')}).", code="wo_invalid")
    row = cs.cons_issue(tag.tag_seq, worker, wo_seq, qty, container_no=body.get("container_no"), crew_seq=ctx.crew_seq,
                        by_worker=ctx.require_worker(), term_seq=ctx.term_seq, now=now, session=s)
    out = _one(ctx, row)
    note = " (본인 불출)" if row.self_issue else ""
    return to_json_value({"issue": out, "message": f"{tag.tag_no} {qty} {tag.unit_cd} 불출했습니다{note}."})


@router.post("/cons/issues/{issue_seq}/return", summary="용접재료 반납")
@pop_api("WD.CONS.ISSUE", program=PROGRAM, action="저장")
def post_return(issue_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _issue_of(ctx, issue_seq)
    qr = _need(body, "qty_returned", "반납 수량")
    row = cs.cons_return(i.issue_seq, qr, body.get("qty_scrapped") or 0, redry_needed=body.get("redry_needed"),
                         reason=body.get("remark"), remark=body.get("remark"), by_worker=ctx.require_worker(), now=_now(ctx),
                         session=ctx.session)
    return to_json_value({"issue": _one(ctx, row), "message": "반납했습니다."})


@router.post("/cons/issues/{issue_seq}/scrap", summary="용접재료 폐기")
@pop_api("WD.CONS.ISSUE", program=PROGRAM, action="저장")
def post_scrap(issue_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _issue_of(ctx, issue_seq)
    row = cs.cons_scrap(i.issue_seq, body.get("qty_scrapped"), reason=body.get("reason") or body.get("remark"),
                        by_worker=ctx.require_worker(), now=_now(ctx), session=ctx.session)
    return to_json_value({"issue": _one(ctx, row), "message": "폐기했습니다."})


# ---------------------------------------------------------------- 건조 기록 (P04-06 [건조] 창)


@router.post("/cons/dry", summary="용접재료 건조·보관 투입·꺼냄 기록")
@pop_api("WD.CONS.DRY", program=PROGRAM, action="저장")
def post_dry(ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    now = _now(ctx)
    tag = _tag_of(ctx, _int(_need(body, "tag_seq", "식별표"), "식별표"))
    act = str(_need(body, "act_kind", "동작")).strip()
    start, end = _dt(body.get("start_at")), _dt(body.get("end_at"))
    if act == "건조" and start is None and end is None and body.get("hours") not in (None, ""):
        try:
            hours = Decimal(str(body["hours"]))
        except InvalidOperation:
            raise Invalid("건조 시간을 숫자로 넣으십시오.", code="dry_condition") from None
        if hours <= 0:
            raise Invalid("건조 시간은 0보다 커야 합니다.", code="dry_condition")
        end, start = now, now - timedelta(seconds=int(hours * 3600))
    row, warn = cs.cons_dry_record(tag.tag_seq, act, str(_need(body, "oven_no", "오븐 번호")), _need(body, "temp_c", "온도"),
                                   qty=body.get("qty"), start_at=start, end_at=end, oven_gauge_no=body.get("oven_gauge_no"),
                                   remark=body.get("remark"), by_worker=ctx.require_worker(), term_seq=ctx.term_seq, now=now, session=s)
    msg = f"{tag.tag_no} {act} 기록을 남겼습니다."
    if warn:
        msg += f" 경고: {warn}"
    return to_json_value({"dry_seq": row.dry_seq, "warnings": [warn] if warn else [], "message": msg,
                          "tag": cs.tag_view(s, tag, now)})


def _dt(v) -> datetime | None:
    if v in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        raise Invalid("일시 형식이 맞지 않습니다.", code="invalid_field") from None
