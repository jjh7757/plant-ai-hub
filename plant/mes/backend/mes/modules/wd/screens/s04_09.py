"""04-09 용접재료건조기록 (MES 04 5.17절, 6.4절 `wd_cons_dry`, 7.7절, 8.2절). 폴더 `[MES] 자재식별`.

- 조회 시트 한 장 + [건조] [보관 투입] [꺼냄] 버튼(기능 `WD.CONS.DRY`. `FOREMAN`·`WORKER`·`WELDENG`). 버튼마다 식별표 번호·오븐 번호·온도를 입력 창에서 받는다.
- 규칙 ①~④는 `cons_services.cons_dry_record`(P04-06 건조 창과 같은 처리). 오븐 온도계 교정이 만료면 막지 않고 저장하고, 응답 메시지와
  `warnings`에 "오븐 온도계 교정 만료 — 05-15"를 싣고 기록의 `gauge_warn`을 켠다.
- 조회조건: 공장★, 일자(기간, 시작 시각 기준. 기본 오늘), 오븐 번호, 재료 분류, 식별표 번호. 시트의 `일시`는 기록한 시각(`created_at`)이다.
- 쓰기 권한은 폴더 `[MES] 자재식별` 화면 권한(읽고쓰기)과 기능 권한으로 판정한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ...md.models import MdItem, MdWorker
from ...mt.models import MtIdtag
from ...sy.models import SyPopTerminal
from .. import cons_services as cs
from ..models import WdConsDry, WdConsumable
from ._cons_common import day_range, need_read_plant, need_write_plant, plant_cond, to_date, who

PID = "04-09"
FUNC = "WD.CONS.DRY"

COLS = [
    F("dry_seq", "건조 기록", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("created_at", "일시", "datetime", readonly=True, width=140),
    F("act_kind", "동작", "code", major="4513", readonly=True, width=80),
    F("tag_no", "식별표 번호", readonly=True, width=120),
    F("item_name", "재료", readonly=True, width=130),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("qty", "수량", "qty", readonly=True, width=80),
    F("oven_no", "오븐 번호", readonly=True, width=80),
    F("oven_gauge_no", "오븐 온도계", readonly=True, width=100),
    F("temp_c", "온도(°C)", "int", readonly=True, width=70),
    F("start_at", "시작", "datetime", readonly=True, width=140),
    F("end_at", "끝", "datetime", readonly=True, width=140),
    F("redry_count", "재건조 횟수", "int", readonly=True, width=80),
    F("gauge_warn", "교정 경고", "check", readonly=True, width=70),
    F("by_worker_nm", "한 사람", readonly=True, width=90),
    F("term_no", "단말", readonly=True, width=100),
    F("remark", "비고", readonly=True, width=160),
]


def _params(*, with_end: bool) -> list:
    base = [
        F("tag_no", "식별표 번호", required=True),
        F("oven_no", "오븐 번호", required=True),
        F("oven_gauge_no", "오븐 온도계(05 계측기 번호)"),
        F("temp_c", "온도(°C)", "int", required=True),
        F("qty", "수량(비우면 식별표 수량)", "qty"),
        F("start_at", "시작 시각" if with_end else "일시(비우면 지금)", "datetime", required=with_end),
    ]
    if with_end:
        base.append(F("end_at", "끝 시각", "datetime", required=True))
    base.append(F("remark", "비고"))
    return base


@screen(PID)
class ConsDryScreen(Screen):
    module = "wd"
    name = "용접재료건조기록"
    kind = "처리"
    cond = [
        plant_cond(required=True),
        F("day_from", "일자(부터)", "date", default="today"),
        F("day_to", "일자(까지)", "date", default="today"),
        F("oven_no", "오븐 번호"),
        F("aws_class", "재료 분류"),
        F("tag_no", "식별표 번호"),
    ]
    sheets = [Sheet(id="dry", label="건조 기록", key=["dry_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [
        Action(id="dry", label="건조", need="rw", scope="none", action_cd=FUNC, params=_params(with_end=True)),
        Action(id="put", label="보관 투입", need="rw", scope="none", action_cd=FUNC, params=_params(with_end=False)),
        Action(id="take", label="꺼냄", need="rw", scope="none", action_cd=FUNC, params=_params(with_end=False)),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        t1, t2 = day_range(to_date(cond.get("day_from")), to_date(cond.get("day_to")))
        q = select(WdConsDry).where(WdConsDry.plant_seq == plant)
        if t1:
            q = q.where(WdConsDry.start_at >= t1)
        if t2:
            q = q.where(WdConsDry.start_at < t2)
        if cond.get("oven_no"):
            q = q.where(WdConsDry.oven_no.contains(str(cond["oven_no"]).strip()))
        if cond.get("aws_class"):
            q = q.where(WdConsDry.cons_seq.in_(select(WdConsumable.cons_seq).where(
                WdConsumable.aws_class.contains(str(cond["aws_class"]).strip()))))
        if cond.get("tag_no"):
            q = q.where(WdConsDry.tag_seq.in_(select(MtIdtag.tag_seq).where(MtIdtag.tag_no.contains(str(cond["tag_no"]).strip()))))
        objs = list(s.scalars(q.order_by(WdConsDry.start_at.desc(), WdConsDry.dry_seq.desc())))
        tags = {t.tag_seq: t for t in s.scalars(select(MtIdtag).where(MtIdtag.tag_seq.in_({o.tag_seq for o in objs} or {-1})))}
        items = {i.item_seq: i.item_name for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_(
            {t.item_seq for t in tags.values()} or {-1})))}
        names = {w: n for w, n in s.execute(select(MdWorker.worker_seq, MdWorker.worker_name).where(
            MdWorker.worker_seq.in_({o.by_worker for o in objs if o.by_worker} or {-1})))}
        terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.term_seq.in_(
            {o.term_seq for o in objs if o.term_seq} or {-1})))}
        rows = []
        for o in objs:
            t = tags.get(o.tag_seq)
            r = {c.name: getattr(o, c.name, None) for c in COLS if hasattr(WdConsDry, c.name)}
            r.update(tag_no=t.tag_no if t else None, item_name=items.get(t.item_seq) if t else None, lot_no=t.lot_no if t else None,
                     by_worker_nm=names.get(o.by_worker), term_no=terms.get(o.term_seq))
            rows.append(r)
        return {"head": None, "sheets": {"dry": {"rows": rows}}}

    # ---------- 처리 ----------
    def _record(self, ctx: ScreenContext, act: str, params: dict) -> dict:
        s = ctx.session
        tag = s.scalars(select(MtIdtag).where(MtIdtag.tag_no == str(params["tag_no"]).strip())).first()
        if tag is None:
            raise Invalid("없는 식별표 번호입니다.")
        need_write_plant(ctx, tag.plant_seq, "건조 기록")
        row, warn = cs.cons_dry_record(
            tag.tag_seq, act, params["oven_no"], params["temp_c"], qty=params.get("qty"), start_at=params.get("start_at"),
            end_at=params.get("end_at"), oven_gauge_no=params.get("oven_gauge_no"), remark=params.get("remark"), by_worker=who(ctx),
            now=clock.now(), session=s)
        warnings = [warn] if warn else []
        msg = f"{tag.tag_no} {act} 기록을 남겼습니다(재건조 {row.redry_count}회)."
        if warn:
            msg += f" 경고: {warn}"
        return {"message": msg, "warnings": warnings, "result": {"dry_seq": row.dry_seq}}

    def action_dry(self, ctx, key, rows, params) -> dict:
        return self._record(ctx, "건조", params)

    def action_put(self, ctx, key, rows, params) -> dict:
        return self._record(ctx, "보관투입", params)

    def action_take(self, ctx, key, rows, params) -> dict:
        return self._record(ctx, "꺼냄", params)
