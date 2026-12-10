"""03-08 절단피스조회 (MES 03 5.20절) — 처리 화면. 식별표 > 피스 > 다시 자른 피스(트리를 들여쓴 평평한 시트) + 아래 탭 [절단 기록].

- 조회조건: 공장★, 절단일(기간), 식별표 번호, 피스 번호, 용해번호, 품명, 상태(3514), ☐잔재만, ☐이기 확인 대기만, 프로젝트, 호기, 투입 작업지시번호.
- 시트의 행을 고르면(`select_query`) 그 식별표의 절단 기록이 아래 탭에 온다.
- 버튼: [이기 확인](`MT.TRANSFER.VERIFY`, 자른 사람과 같은 사람은 불가), [위치](`MT.RECEIVE`), [폐기](`MT.PIECE.SCRAP`, 사유★, 투입된 피스 불가),
  [라벨 재출력](03-11 PDF). 피스의 용해번호·LotNo는 고칠 수 없다(식별표에서 물려받음).
- 데이터 권한: 읽기 공장, 식별표 등급이 열람 상한 이하인 것만(8.3절).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdItem
from ...pp.models import PpResult
from ...sy import services as _sy
from ...wo.models import WoWorkorder
from .. import cut_services as cs
from .. import tag_services as ts
from ..models import MtCut, MtIdtag, MtInput, MtPiece
from ..view import worker_name_map
from ._common import like, my_worker, need_grade, need_read_plant, need_rows, need_write_plant, plant_cond, run, scope_of, truth

LIMIT = 2000

PIECE_COLS = [
    F("piece_seq", "피스", "int", hidden=True),
    F("piece_no", "피스 번호", readonly=True, width=190),
    F("origin_no", "원(식별표·피스)", readonly=True, width=150),
    F("item_name", "품명", readonly=True, width=140),
    F("heat_no", "용해번호", readonly=True, width=100),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("length_mm", "길이(mm)", "int", readonly=True, width=80),
    F("qty", "수량", "qty", readonly=True, width=80),
    F("unit_cd", "단위", readonly=True, width=50),
    F("dims_text", "치수", readonly=True, width=100),
    F("is_remnant", "잔재", "check", readonly=True, width=50),
    F("transfer_method", "이기방법", "code", major="3513", readonly=True, width=70),
    F("transfer_mark", "이기 표시", readonly=True, width=190),
    F("transfer_by_nm", "이기한 사람", readonly=True, width=90),
    F("verified_by_nm", "이기 확인한 사람", readonly=True, width=100),
    F("verified_at", "이기 확인일시", "datetime", readonly=True, width=140),
    F("status", "상태", "code", major="3514", readonly=True, width=70),
    F("location", "위치", readonly=True, width=120),
    F("cut_result_no", "절단 실적번호", readonly=True, width=130),
    F("cut_at", "절단일시", "datetime", readonly=True, width=140),
    F("input_wo_no", "투입 작업지시번호", readonly=True, width=120),
    F("input_result_no", "투입 실적번호", readonly=True, width=130),
    F("tag_seq", "식별표", "int", hidden=True),
]
CUT_COLS = [
    F("cut_seq", "절단", "int", hidden=True),
    F("cut_at", "절단일시", "datetime", readonly=True, width=140),
    F("src_label", "원재", readonly=True, width=190),
    F("consumed_qty", "사용 수량", "qty", readonly=True, width=90),
    F("stock_length_mm", "원재 길이(mm)", "int", readonly=True, width=100),
    F("kerf_mm", "절단 여유(mm)", "int", readonly=True, width=100),
    F("loss_qty", "손실", "qty", readonly=True, width=80),
    F("result_no", "실적번호", readonly=True, width=130),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("cut_by_nm", "자른 사람", readonly=True, width=90),
    F("remark", "비고", readonly=True, width=200),
]


def piece_rows(s, pieces: list[MtPiece]) -> list[dict]:
    """트리 순서(식별표 → 원 피스 → 다시 자른 피스)로 `piece_no`를 들여써 돌려준다."""
    by_parent: dict[int | None, list[MtPiece]] = {}
    for p in pieces:
        by_parent.setdefault(p.parent_piece_seq, []).append(p)
    in_set = {p.piece_seq for p in pieces}
    roots = [p for p in pieces if p.parent_piece_seq is None or p.parent_piece_seq not in in_set]
    items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({p.item_seq for p in pieces} or {-1})))}
    tags = {t.tag_seq: t for t in s.scalars(select(MtIdtag).where(MtIdtag.tag_seq.in_({p.tag_seq for p in pieces} or {-1})))}
    pno = {p.piece_seq: p.piece_no for p in pieces}
    cuts = {c.cut_seq: c for c in s.scalars(select(MtCut).where(MtCut.cut_seq.in_({p.cut_seq for p in pieces} or {-1})))}
    results = {r.result_seq: r.result_no for r in s.scalars(select(PpResult).where(PpResult.result_seq.in_({c.result_seq for c in cuts.values()} or {-1})))}
    inputs: dict[int, MtInput] = {}
    for i in s.scalars(select(MtInput).where(MtInput.piece_seq.in_(in_set or {-1}), MtInput.status == _sy.code("3516", "투입", session=s))):
        inputs[i.piece_seq] = i
    wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({i.wo_seq for i in inputs.values()} or {-1})))}
    in_results = {r.result_seq: r.result_no for r in s.scalars(select(PpResult).where(PpResult.result_seq.in_({i.result_seq for i in inputs.values()} or {-1})))}
    names = worker_name_map(s, {p.transfer_by for p in pieces} | {p.verified_by for p in pieces})
    out: list[dict] = []

    def add(p: MtPiece, depth: int) -> None:
        it, tg, ct, inp = items.get(p.item_seq), tags.get(p.tag_seq), cuts.get(p.cut_seq), inputs.get(p.piece_seq)
        out.append({
            "piece_seq": p.piece_seq, "tag_seq": p.tag_seq, "piece_no": ("　" * depth + ("└ " if depth else "") + p.piece_no),
            "origin_no": pno.get(p.parent_piece_seq) if p.parent_piece_seq else (tg.tag_no if tg else None),
            "item_name": it.item_name if it else None, "heat_no": p.heat_no, "lot_no": p.lot_no, "length_mm": p.length_mm, "qty": p.qty,
            "unit_cd": p.unit_cd, "dims_text": p.dims_text, "is_remnant": bool(p.is_remnant), "transfer_method": p.transfer_method,
            "transfer_mark": p.transfer_mark, "transfer_by_nm": names.get(p.transfer_by), "verified_by_nm": names.get(p.verified_by),
            "verified_at": p.verified_at, "status": p.status, "location": p.location, "cut_result_no": results.get(ct.result_seq) if ct else None,
            "cut_at": ct.cut_at if ct else None, "input_wo_no": wos.get(inp.wo_seq) if inp else None,
            "input_result_no": in_results.get(inp.result_seq) if inp else None})
        for ch in sorted(by_parent.get(p.piece_seq, []), key=lambda x: x.piece_no):
            add(ch, depth + 1)

    for r in sorted(roots, key=lambda x: (tags[x.tag_seq].tag_no if x.tag_seq in tags else "", x.piece_no)):
        add(r, 0)
    return out


@screen("03-08")
class CutPieceScreen(Screen):
    module = "mt"
    name = "절단피스조회"
    kind = "처리"
    cond = [
        plant_cond(),
        F("cut_from", "절단일(부터)", "date"), F("cut_to", "절단일(까지)", "date"),
        F("tag_no", "식별표 번호"), F("piece_no", "피스 번호"), F("heat_no", "용해번호"), F("item_name", "품명"),
        F("status", "상태", "code", major="3514"), F("remnant_only", "잔재만", "check"), F("verify_wait_only", "이기 확인 대기만", "check"),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("input_wo_no", "투입 작업지시번호"),
    ]
    sheets = [
        Sheet(id="piece", label="식별표 > 피스", key=["piece_seq"], columns=PIECE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="cuts", label="절단 기록", key=["cut_seq"], columns=CUT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [Tab(id="cuts", label="절단 기록", blocks=["cuts"])]
    actions = [
        Action(id="verify", label="이기 확인", need="rw", scope="rows", ask="고른 피스의 이기를 확인하시겠습니까?", action_cd="MT.TRANSFER.VERIFY"),
        Action(id="location", label="위치", need="rw", scope="rows", action_cd="MT.RECEIVE", params=[F("location", "위치")]),
        Action(id="scrap", label="폐기", need="rw", scope="rows", action_cd="MT.PIECE.SCRAP", ask="고른 피스를 폐기하시겠습니까?",
               params=[F("reason", "폐기 사유", "textarea", required=True)]),
        Action(id="print", label="라벨 재출력", need="read", scope="rows", action_cd="MT.RECEIVE"),
    ]

    def _cut_rows(self, ctx: ScreenContext, tag_seq: int) -> list[dict]:
        s = ctx.session
        cuts = list(s.scalars(select(MtCut).where(MtCut.tag_seq == tag_seq).order_by(MtCut.cut_seq)))
        names = worker_name_map(s, {c.cut_by for c in cuts})
        tag = s.get(MtIdtag, tag_seq)
        out = []
        for c in cuts:
            res, wo = s.get(PpResult, c.result_seq), s.get(WoWorkorder, c.wo_seq)
            src = s.get(MtPiece, c.src_piece_seq) if c.src_piece_seq else None
            out.append({"cut_seq": c.cut_seq, "cut_at": c.cut_at, "src_label": f"{c.src_kind} {src.piece_no if src else (tag.tag_no if tag else '')}",
                        "consumed_qty": c.consumed_qty, "stock_length_mm": c.stock_length_mm, "kerf_mm": c.kerf_mm, "loss_qty": c.loss_qty,
                        "result_no": res.result_no if res else None, "erp_wo_no": wo.erp_wo_no if wo else None,
                        "cut_by_nm": names.get(c.cut_by), "remark": c.remark})
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("piece_seq"):
            p = s.get(MtPiece, int(key["piece_seq"]))
            if p is None:
                raise NotFound("없는 피스입니다. 다시 조회하십시오.")
            need_read_plant(ctx, p.plant_seq)
            self._need_grade(ctx, p)
            return {"head": None, "sheets": {"cuts": {"rows": self._cut_rows(ctx, p.tag_seq)}}}
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        sc = scope_of(ctx)
        q = select(MtPiece).where(MtPiece.plant_seq == plant,
                                  MtPiece.tag_seq.in_(select(MtIdtag.tag_seq).where(MtIdtag.sec_grade.in_(sc.grades or ["-"]))))
        if cond.get("cut_from") or cond.get("cut_to"):
            cq = select(MtCut.cut_seq)
            if cond.get("cut_from"):
                cq = cq.where(MtCut.cut_at >= datetime.combine(cond["cut_from"], time.min))
            if cond.get("cut_to"):
                cq = cq.where(MtCut.cut_at < datetime.combine(cond["cut_to"] + timedelta(days=1), time.min))
            q = q.where(MtPiece.cut_seq.in_(cq))
        if cond.get("tag_no"):
            q = q.where(MtPiece.tag_seq.in_(select(MtIdtag.tag_seq).where(MtIdtag.tag_no.like(like(cond["tag_no"])))))
        if cond.get("piece_no"):
            q = q.where(MtPiece.piece_no.like(like(cond["piece_no"])))
        if cond.get("heat_no"):
            q = q.where(MtPiece.heat_no.like(like(cond["heat_no"])))
        if cond.get("item_name"):
            q = q.where(MtPiece.item_seq.in_(select(MdItem.item_seq).where(MdItem.item_name.like(like(cond["item_name"])))))
        if cond.get("status"):
            q = q.where(MtPiece.status == cond["status"])
        if truth(cond.get("remnant_only")):
            q = q.where(MtPiece.is_remnant == True)  # noqa: E712
        if truth(cond.get("verify_wait_only")):
            q = q.where(MtPiece.status == _sy.code("3514", "이기대기", session=s))
        for col in ("pjt_no", "unit_no"):
            if cond.get(col):
                q = q.where(getattr(MtPiece, col).like(like(cond[col])))
        if cond.get("input_wo_no"):
            q = q.where(MtPiece.piece_seq.in_(
                select(MtInput.piece_seq).join(WoWorkorder, WoWorkorder.wo_seq == MtInput.wo_seq)
                .where(WoWorkorder.erp_wo_no.like(like(cond["input_wo_no"])), MtInput.piece_seq.is_not(None))))
        pieces = list(s.scalars(q.order_by(MtPiece.piece_no).limit(LIMIT)))
        return {"head": None, "sheets": {"piece": {"rows": piece_rows(s, pieces)}, "cuts": {"rows": []}}}

    # ------------------------------------------------------------ 버튼
    def _need_grade(self, ctx: ScreenContext, p: MtPiece) -> None:
        """피스의 등급 = 그 피스가 나온 식별표의 등급."""
        tag = ctx.session.get(MtIdtag, p.tag_seq)
        need_grade(ctx, tag.sec_grade if tag else None, "이 피스의 식별표")

    def _pieces(self, ctx: ScreenContext, rows: list[dict], *, write: bool) -> list[MtPiece]:
        out = []
        for seq in need_rows(rows, "piece_seq", "피스"):
            p = ctx.session.get(MtPiece, seq)
            if p is None:
                raise NotFound("없는 피스입니다. 다시 조회하십시오.")
            (need_write_plant if write else need_read_plant)(ctx, p.plant_seq)
            self._need_grade(ctx, p)
            out.append(p)
        return out

    def action_verify(self, ctx, key, rows, params) -> dict:
        ps = self._pieces(ctx, rows, write=True)
        for p in ps:
            run(cs.mt_piece_transfer_verify, p.piece_seq, my_worker(ctx), session=ctx.session)
        return {"message": f"{len(ps)}개 피스의 이기를 확인했습니다."}

    def action_location(self, ctx, key, rows, params) -> dict:
        ps = self._pieces(ctx, rows, write=True)
        for p in ps:
            run(ts.mt_set_location, "피스", p.piece_seq, params.get("location"), session=ctx.session)
        return {"message": f"{len(ps)}개 피스의 위치를 저장했습니다."}

    def action_scrap(self, ctx, key, rows, params) -> dict:
        ps = self._pieces(ctx, rows, write=True)
        for p in ps:
            run(cs.mt_piece_scrap, p.piece_seq, params.get("reason"), worker_seq=my_worker(ctx), session=ctx.session)
        return {"message": f"{len(ps)}개 피스를 폐기했습니다."}

    def action_print(self, ctx, key, rows, params) -> dict:
        ps = self._pieces(ctx, rows, write=False)
        return {"message": "라벨 PDF를 엽니다.", "open_url": "/api/v1/mes/mt/labels?kind=piece&no=" + ",".join(p.piece_no for p in ps)}
