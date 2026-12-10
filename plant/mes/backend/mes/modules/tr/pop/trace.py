"""P06-01 LOT-추적 POP API (MES 06 5.17절, 8.4절, 9.2절 `GET /api/v1/pop/tr/lookup?code=`).

POP 머리 띠의 [LOT-추적]이 여는 조회 창. 식별표·피스·생산 Lot·이음 꼬리표의 QR(또는 번호 키패드)를 읽어 **번호와 상태만** 보인다(파일은 열지 않는다).

| 주소 (`/api/v1/pop/tr`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET lookup?code=` | `TR.POP.LOOKUP`(작업자·반장·검사원, 외부직원도 가능) | QR·번호 글 | `{kind, no, card}` — `kind` = `식별표`·`피스`·`생산Lot`·`이음`. `card`의 모양은 아래 |

`card` (설계서 5.17절 "결과 카드"):
- 식별표·피스: `{no, item_no, item_name, spec, lot_no, heat_no, cert_no(환경설정 tr.pop_show_cert_no가 꺼지면 None), verify_result_name, status_name, remain_qty, unit, location,
  origin(원 식별표 번호 또는 원 피스 사슬 `[…]`), input{wo_no, result_no, input_at} 또는 None, joints[이음번호](모재로 쓰인 이음)}`
- 생산 Lot: `{no, item_no, item_name, status_name, done_at, upper_wo_no(상위 투입 작업지시 번호)}`
- 이음: `{no, status_name, repair_rev, base_a{no, heat_no}, base_b{…}, welders[스탬프], wps, last_insp_no, last_insp_judge, open_ncr_no}`

규칙(설계서 5.17절): ① 번호와 상태만. ② 단말의 공장과 다른 공장의 번호는 403 `other_plant`("다른 공장"). ③ **색인이 아니라 원본 처리**(03 `mt_tag_get`·`mt_piece_get`·`prod_lot_of`, 04 `joint_get`)로
한 건만 읽는다(현장의 판단은 원본으로 한다). ④ QR 해석은 03 `mt_scan_resolve(code)`, `None`이면 04 이음 꼬리표(이음번호)로 보고 `joint_get`으로 읽는다. 찾지 못하면 404 `not_found`.
관리 화면 API(`/api/v1/mes/tr`)를 POP 세션으로 부르면 01 `@screen`이 401이다(8.4절).
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import select

from plant_common.errors import Forbidden, NotFound

from ...md.models import MdItem
from ...mt.models import MtProdLot
from ...mt.services import mt_piece_get, mt_scan_resolve, mt_tag_get
from ...nc.models import NcNcr, NcNcrTarget
from ...qi.models import QiInsp
from ...sy import services as _sy
from ...sy.pop_services import PopCtx, pop_api
from ...wd.services import joint_get
from ...wo.models import WoWorkorder

router = APIRouter(prefix="/api/v1/pop/tr", tags=["pop-tr"])


def _plant(ctx: PopCtx, plant_seq: int | None) -> None:
    if plant_seq != ctx.plant_seq:
        raise Forbidden("다른 공장의 번호입니다.", code="other_plant")


def _show_cert(ctx: PopCtx) -> bool:
    return _sy.env_bool("tr.pop_show_cert_no", True, session=ctx.session)


def _tag_card(ctx: PopCtx, seq: int) -> dict:
    s = ctx.session
    t = mt_tag_get(seq, session=s)
    if t is None:
        raise NotFound("식별표를 찾지 못했습니다.", code="not_found")
    _plant(ctx, t["plant_seq"])
    item = s.get(MdItem, t["item_seq"])
    return {"no": t["tag_no"], "item_no": t["item_no"], "item_name": t["item_name"], "spec": item.spec if item else None, "lot_no": t["lot_no"], "heat_no": t["heat_no"],
            "cert_no": t["mill_cert_no"] if _show_cert(ctx) else None, "verify_result_name": t["verify"]["result_name"], "status_name": t["status_name"],
            "remain_qty": t["remain_qty"], "unit": t["unit_cd"], "location": t.get("location"), "origin": None, "input": _input_of(s, tag_seq=seq),
            "joints": _joints_using(s, tag_seq=seq)}


def _joints_using(s, *, tag_seq: int | None = None, piece_seq: int | None = None) -> list[str]:
    """그 식별표·피스를 모재(A·B)로 쓴 이음번호."""
    from ...wd.models import WdJoint

    out: set[str] = set()
    kind = {"식별표": _sy.code("3515", "식별표", session=s), "피스": _sy.code("3515", "피스", session=s)}
    for side in ("a", "b"):
        kc, sc = getattr(WdJoint, f"base_{side}_kind"), getattr(WdJoint, f"base_{side}_seq")
        if tag_seq is not None:  # 식별표를 직접 모재로 쓴 이음 + 그 식별표의 피스를 모재로 쓴 이음
            out |= set(s.scalars(select(WdJoint.joint_no).where(kc == kind["식별표"], sc == tag_seq, WdJoint.is_void == False)))  # noqa: E712
            from ...mt.models import MtPiece

            pieces = list(s.scalars(select(MtPiece.piece_seq).where(MtPiece.tag_seq == tag_seq)))
            if pieces:
                out |= set(s.scalars(select(WdJoint.joint_no).where(kc == kind["피스"], sc.in_(pieces), WdJoint.is_void == False)))  # noqa: E712
        if piece_seq is not None:
            out |= set(s.scalars(select(WdJoint.joint_no).where(kc == kind["피스"], sc == piece_seq, WdJoint.is_void == False)))  # noqa: E712
    return sorted(out)


def _input_of(s, *, tag_seq: int | None = None, piece_seq: int | None = None) -> dict | None:
    """지금 `투입` 상태인 가장 최근 투입 {wo_no, result_no, input_at}."""
    from ...mt.models import MtInput
    from ...pp.models import PpResult

    q = select(MtInput).where(MtInput.status == _sy.code("3516", "투입", session=s))
    q = q.where(MtInput.piece_seq == piece_seq) if piece_seq is not None else q.where(MtInput.tag_seq == tag_seq)
    i = s.scalars(q.order_by(MtInput.input_seq.desc())).first()
    if i is None:
        return None
    w, r = s.get(WoWorkorder, i.wo_seq), s.get(PpResult, i.result_seq)
    return {"wo_no": w.erp_wo_no if w else None, "result_no": r.result_no if r else None, "input_at": i.input_at}


def _piece_card(ctx: PopCtx, seq: int) -> dict:
    s = ctx.session
    p = mt_piece_get(seq, session=s)
    if p is None:
        raise NotFound("피스를 찾지 못했습니다.", code="not_found")
    _plant(ctx, p["plant_seq"])
    item = s.get(MdItem, p["item_seq"])
    inp = _input_of(s, piece_seq=seq)
    return {"no": p["piece_no"], "item_no": p["item_no"], "item_name": p["item_name"], "spec": item.spec if item else None, "lot_no": p["lot_no"], "heat_no": p["heat_no"],
            "cert_no": p["mill_cert_no"] if _show_cert(ctx) else None,
            "verify_result_name": (mt_tag_get(p["tag_seq"], session=s) or {}).get("verify", {}).get("result_name"), "status_name": p["status_name"],
            "remain_qty": p["qty"], "unit": p["unit_cd"], "location": p.get("location"), "origin": {"tag_no": p["tag_no"], "parent_chain": p["parent_chain"]},
            "input": inp, "joints": _joints_using(s, piece_seq=seq)}


def _lot_card(ctx: PopCtx, seq: int) -> dict:
    s = ctx.session
    lot = s.get(MtProdLot, seq)
    if lot is None:
        raise NotFound("생산 Lot을 찾지 못했습니다.", code="not_found")
    _plant(ctx, lot.plant_seq)
    item = s.get(MdItem, lot.item_seq)
    up = s.get(WoWorkorder, lot.used_wo_seq) if lot.used_wo_seq else None
    return {"no": lot.lot_no, "item_no": item.item_no if item else None, "item_name": item.item_name if item else None, "status_name": _sy.code_name(lot.status, session=s),
            "done_at": lot.done_at, "upper_wo_no": up.erp_wo_no if up else None}


def _joint_card(ctx: PopCtx, joint_no: str) -> dict:
    s = ctx.session
    j = joint_get(joint_no, session=s)
    if j is None:
        raise NotFound("찾지 못한 번호입니다.", code="not_found")
    _plant(ctx, j["plant_seq"])
    stamps = list(dict.fromkeys(w["stamp_no"] for w in j["welders"]))
    wps = j["wps"] and f"{j['wps']['wps_no']} Rev.{j['wps']['rev_no']}"
    last = None
    if j.get("last_insp_no"):
        i = s.scalars(select(QiInsp).where(QiInsp.insp_no == j["last_insp_no"])).first()
        last = _sy.code_name(i.judge, session=s) if i is not None and i.judge else None
    open_ncr = s.scalars(select(NcNcr.ncr_no).join(NcNcrTarget, NcNcrTarget.ncr_seq == NcNcr.ncr_seq)
                         .where(NcNcrTarget.joint_seq == j["joint_seq"], NcNcr.ncr_no.is_not(None),
                                NcNcr.status != _sy.code("6036", "종결", session=s)).order_by(NcNcr.ncr_seq)).first()
    return {"no": j["joint_no"], "status_name": j["status_name"], "repair_rev": j["repair_rev"],
            "base_a": {"no": j["base_a"]["no"], "heat_no": j["base_a"]["heat"]}, "base_b": {"no": j["base_b"]["no"], "heat_no": j["base_b"]["heat"]},
            "welders": stamps, "wps": wps, "last_insp_no": j.get("last_insp_no"), "last_insp_judge": last, "open_ncr_no": open_ncr}


@router.get("/lookup")
@pop_api("TR.POP.LOOKUP", program="P06-01", action="조회")
def lookup(ctx: PopCtx, code: str = Query(..., min_length=1, max_length=60)):
    s = ctx.session
    hit = mt_scan_resolve(code, session=s)
    if hit is not None:
        kind, seq = hit["kind"], hit["seq"]
        card = {"식별표": _tag_card, "피스": _piece_card, "생산Lot": _lot_card}[kind](ctx, seq)
        return {"kind": kind, "no": card["no"], "card": card}
    text = code.strip()
    if text:
        card = _joint_card(ctx, text)  # 03이 모르는 글은 04 이음 꼬리표(이음번호)로 본다
        return {"kind": "이음", "no": card["no"], "card": card}
    raise NotFound("찾지 못한 번호입니다.", code="not_found")
