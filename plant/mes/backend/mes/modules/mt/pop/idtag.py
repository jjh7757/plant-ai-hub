"""P03-09 자재식별 POP API (MES 03 5.10절, 9.10절 `/api/v1/pop/mt/…` 중 수령·식별표·대조·스캔).

| 주소 (`/api/v1/pop/mt`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET issues` | — (조회) | — | `{rows: [{issue_seq, out_date, erp_out_no, erp_out_serl, erp_wo_no, item_no, item_name, spec, lot_no, heat_no, qty, unit_cd, untagged_qty, cert_state(없음·대기·완료·실패), file_count, recv_kind_name, recv_status_name, mine}]}` 단말 공장의 수령대기·수령 출고 통지. 이 작업반에 배분된 작업지시의 것이 먼저(`mine`) |
| `POST issues/{출고 통지}/receive` | `MT.RECEIVE` | — | `{issue_seq, recv_status_name, warnings[]}` |
| `GET tags` | — | — | `{rows: [{tag_seq, tag_no, issue_seq, item_name, lot_no, heat_no, qty, remain_qty, unit_cd, status_name, location, print_count, cert_ready}]}` 단말 공장의 열린 식별표(발행·대조완료·불일치) |
| `POST tags` | `MT.RECEIVE` | `{issue_seq, qtys: ["…"](나누어 발행이면 여럿) 또는 qty, location?}` | `{tags: [{tag_seq, tag_no, qty, unit_cd}]}` |
| `POST tags/{식별표}/verify` | `MT.HEAT.VERIFY` | `{stamp_heat_no, cert_heat_no, note?, photo?: {name, data_b64}}` | `{tag_no, matched, status_name, verify_result_name, seq_no}` |
| `POST tags/{식별표}/print` | `MT.RECEIVE` | — | PDF(라벨 한 장. 출력 횟수가 오르고 응답 머리 `X-Print-Count`) |
| `POST tags/{식별표}/location` | `MT.RECEIVE` | `{location}` | `{tag_no, location}` |
| `GET issues/{출고 통지}/cert` | — | — | `{files: [{serl, name, page_count, ready}], pages_url}` 성적서 사본(화면 보기 쪽은 `GET /api/v1/pop/attach/{묶음}/{순번}/pages/{쪽}`) |
| `GET scan?code=` | — | QR·바코드 글 | `{kind: 식별표·피스·생산Lot, seq, no, detail: {…}}` 못 읽으면 404 `not_found`. 안에서 `mt_scan_resolve` |

- 단말의 공장(`ctx.plant_seq`)과 다른 공장의 자료는 403이다(03 8.3절 POP는 단말의 공장).
- 대조 창의 입력은 ERP 값을 미리 채우지 않는다(5.10절 규칙 ①). 응답의 `heat_no`(ERP 용해번호)는 대조 창에 회색 참고 글로 보일 뿐이고 화면이 입력 칸에
  옮기지 않는다. 서버는 어떤 입력이든 세 값을 견주므로(7.14절) 화면이 ERP 값을 그대로 넣어도 실물·성적서를 본 값이 아니라는 것을 서버가 알 수는 없다.
  막는 장치는 화면(칸을 비워 둠)과 반장·검사원만 대조할 수 있게 한 기능 권한(`MT.HEAT.VERIFY`)이다.
- 오류 본문은 `{code, message}`다. 거절 코드는 `tag_services.MtReject`의 코드(`not_received`, `over_qty`, `cert_missing` …)이다.
"""

from __future__ import annotations

import base64
import binascii

from fastapi import APIRouter, Body, Query, Response
from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen.values import to_json_value

from ...md.models import MdItem
from ...sy import services as _sy
from ...sy.attach_services import attach_list, attach_put
from ...sy.pop_services import PopCtx, pop_api
from ...wo.models import WoWorkorder
from .. import label
from .. import tag_services as ts
from ..models import MtIdtag, MtIssue, MtProdLot
from ..services import mt_piece_get, mt_scan_resolve, mt_tag_get
from ..view import issue_rows

router = APIRouter(prefix="/api/v1/pop/mt", tags=["pop-mt"])

MAX_PHOTO_BYTES = 15 * 1024 * 1024


def _issue(ctx: PopCtx, issue_seq: int) -> MtIssue:
    iss = ctx.session.get(MtIssue, issue_seq)
    if iss is None:
        raise NotFound("없는 출고 통지입니다.")
    if iss.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return iss


def _tag(ctx: PopCtx, tag_seq: int) -> MtIdtag:
    t = ctx.session.get(MtIdtag, tag_seq)
    if t is None:
        raise NotFound("없는 식별표입니다.")
    if t.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return t


def run(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ts.MtReject as e:
        raise ts.to_http(e) from None


# ---------------------------------------------------------------- 수령


@router.get("/issues", summary="수령 대기 출고 통지")
@pop_api(program="P03-09")
def list_issues(ctx: PopCtx):
    s = ctx.session
    codes = [_sy.code("3509", "수령대기", session=s), _sy.code("3509", "수령", session=s)]
    issues = list(s.scalars(select(MtIssue).where(MtIssue.plant_seq == ctx.plant_seq, MtIssue.recv_status.in_(codes))
                            .order_by(MtIssue.out_date.desc(), MtIssue.erp_out_no, MtIssue.erp_out_serl).limit(500)))
    mine_wos = {w.wo_seq for w in s.scalars(select(WoWorkorder).where(WoWorkorder.crew_seq == ctx.crew_seq,
                                                                         WoWorkorder.wo_seq.in_({i.wo_seq for i in issues if i.wo_seq} or {-1})))}
    rows = issue_rows(s, issues)
    for r in rows:
        r["mine"] = bool(r.get("wo_seq") and r["wo_seq"] in mine_wos)
    rows.sort(key=lambda r: not r["mine"])  # 안정 정렬: 이 작업반의 것이 먼저
    keep = ("issue_seq", "out_date", "erp_out_no", "erp_out_serl", "erp_wo_no", "item_no", "item_name", "spec", "lot_no", "heat_no", "qty",
            "unit_cd", "untagged_qty", "cert_state", "file_count", "recv_kind_name", "recv_status_name", "mine")
    return to_json_value({"rows": [{k: r[k] for k in keep} for r in rows]})


@router.post("/issues/{issue_seq}/receive", summary="수령 확인")
@pop_api("MT.RECEIVE", program="P03-09", action="처리")
def receive_issue(issue_seq: int, ctx: PopCtx):
    iss = _issue(ctx, issue_seq)
    r = run(ts.mt_issue_receive, iss.issue_seq, worker_seq=ctx.require_worker(), term_seq=ctx.term_seq, session=ctx.session)
    return {"issue_seq": r["issue_seq"], "recv_status_name": r["recv_status_name"], "warnings": r["warnings"]}


@router.get("/issues/{issue_seq}/cert", summary="성적서 사본 목록")
@pop_api(program="P03-09")
def issue_cert(issue_seq: int, ctx: PopCtx):
    iss = _issue(ctx, issue_seq)
    files = attach_list(iss.attach_group_seq, session=ctx.session) if iss.attach_group_seq else []
    return {"attach_group_seq": iss.attach_group_seq, "pages_url": "/api/v1/pop/attach/{group}/{serl}/pages/{page}",
            "files": [{"serl": f["serl"], "name": f["file_name"], "page_count": f.get("page_count"),
                       "ready": f.get("fetch_status") in (None, "완료")} for f in files]}


# ---------------------------------------------------------------- 식별표


@router.get("/tags", summary="열린 식별표")
@pop_api(program="P03-09")
def list_tags(ctx: PopCtx):
    s = ctx.session
    open_codes = [_sy.code("3511", n, session=s) for n in ("발행", "대조완료", "불일치")]
    tags = list(s.scalars(select(MtIdtag).where(MtIdtag.plant_seq == ctx.plant_seq, MtIdtag.status.in_(open_codes))
                          .order_by(MtIdtag.tag_no.desc()).limit(500)))
    items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({t.item_seq for t in tags} or {-1})))}
    issues = {i.issue_seq: i for i in s.scalars(select(MtIssue).where(MtIssue.issue_seq.in_({t.issue_seq for t in tags} or {-1})))}
    rows = [{"tag_seq": t.tag_seq, "tag_no": t.tag_no, "issue_seq": t.issue_seq, "item_name": items[t.item_seq].item_name if t.item_seq in items else None,
             "lot_no": t.lot_no, "heat_no": t.heat_no, "qty": t.qty, "remain_qty": t.remain_qty, "unit_cd": t.unit_cd, "status_name": _sy.code_name(t.status, session=s),
             "location": t.location, "print_count": t.print_count,
             "cert_ready": ts.cert_ready(s, issues[t.issue_seq]) if t.issue_seq in issues else False} for t in tags]
    return to_json_value({"rows": rows})


@router.post("/tags", summary="식별표 발행(나누어 발행)")
@pop_api("MT.RECEIVE", program="P03-09", action="저장")
def issue_tags(ctx: PopCtx, body: dict = Body(...)):
    iss = _issue(ctx, int(body.get("issue_seq") or 0))
    qtys = body.get("qtys")
    if qtys is None and body.get("qty") is not None:
        qtys = [body["qty"]]
    made = run(ts.mt_tag_issue, iss.issue_seq, list(qtys or []), worker_seq=ctx.require_worker(), term_seq=ctx.term_seq,
               location=body.get("location"), session=ctx.session)
    return to_json_value({"tags": made})


def _photo(ctx: PopCtx, tag: MtIdtag, photo: dict | None) -> int | None:
    if not photo:
        return None
    name = str(photo.get("name") or "photo.jpg")
    try:
        data = base64.b64decode(str(photo.get("data_b64") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise Invalid("사진 데이터가 올바르지 않습니다.") from None
    if not data or len(data) > MAX_PHOTO_BYTES:
        raise Invalid("사진 크기가 비었거나 너무 큽니다.")
    g, _serls = attach_put(tag.verify_attach_group_seq, [(name, data)], tag.sec_grade, tag.data_origin, "03", "mt_idtag", tag.tag_seq,
                           "POP촬영", session=ctx.session)
    return g


@router.post("/tags/{tag_seq}/verify", summary="용해번호 대조")
@pop_api("MT.HEAT.VERIFY", program="P03-09", action="처리")
def verify_tag(tag_seq: int, ctx: PopCtx, body: dict = Body(...)):
    t = _tag(ctx, tag_seq)
    photo_group = _photo(ctx, t, body.get("photo"))
    r = run(ts.mt_tag_verify, t.tag_seq, body.get("stamp_heat_no"), body.get("cert_heat_no"), worker_seq=ctx.require_worker(),
            term_seq=ctx.term_seq, photo_group_seq=photo_group, note=body.get("note"), session=ctx.session)
    return {"tag_no": r["tag_no"], "matched": r["matched"], "status_name": r["status_name"], "verify_result_name": r["verify_result_name"],
            "seq_no": r["seq_no"]}


@router.post("/tags/{tag_seq}/print", summary="식별표 라벨 출력")
@pop_api("MT.RECEIVE", program="P03-09", action="출력")
def print_tag(tag_seq: int, ctx: PopCtx):
    t = _tag(ctx, tag_seq)
    pdf, infos = label.render_one(ctx.session, "tag", [t.tag_no])
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "X-Print-Count": str(infos[0]["print_count"])})


@router.post("/tags/{tag_seq}/location", summary="식별표 위치")
@pop_api("MT.RECEIVE", program="P03-09", action="저장")
def set_location(tag_seq: int, ctx: PopCtx, body: dict = Body(...)):
    t = _tag(ctx, tag_seq)
    run(ts.mt_set_location, "식별표", t.tag_seq, body.get("location"), session=ctx.session)
    return {"tag_no": t.tag_no, "location": t.location}


# ---------------------------------------------------------------- 스캔


@router.get("/scan", summary="QR·바코드 읽기")
@pop_api(program="P03-09")
def scan(ctx: PopCtx, code: str = Query(...)):
    s = ctx.session
    hit = mt_scan_resolve(code, session=s)
    if hit is None:
        raise NotFound("읽은 코드에 맞는 식별표·피스·생산 Lot이 없습니다.")
    if hit["kind"] == "식별표":
        d = mt_tag_get(hit["seq"], session=s)
        detail = {k: d[k] for k in ("tag_no", "item_name", "lot_no", "heat_no", "qty", "remain_qty", "unit_cd", "status_name")}
        plant = d["plant_seq"]
    elif hit["kind"] == "피스":
        d = mt_piece_get(hit["seq"], session=s)
        detail = {k: d[k] for k in ("piece_no", "tag_no", "item_name", "lot_no", "heat_no", "qty", "length_mm", "unit_cd", "status_name", "is_remnant")}
        plant = d["plant_seq"]
    else:
        lot = s.get(MtProdLot, hit["seq"])
        item = s.get(MdItem, lot.item_seq)
        detail = {"lot_no": lot.lot_no, "item_name": item.item_name if item else None, "qty": lot.qty,
                  "status_name": _sy.code_name(lot.status, session=s)}
        plant = lot.plant_seq
    if plant != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return to_json_value({**hit, "detail": detail})
