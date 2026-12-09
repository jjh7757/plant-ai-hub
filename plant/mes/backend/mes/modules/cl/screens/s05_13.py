"""05-13 계측기등록 (MES 05 5.21절, 6.7절 `cl_gauge`, 7.16절, 8.1~8.3절).

- 입력 화면, 시트 하나(머리 없음). 계측기 한 대 = 시트 한 줄. [신규]는 시트의 새 줄, 삭제는 없다(폐기는 [폐기] 버튼, 6.0절: 행을 지우지 않고 상태로 둔다).
- 저장 규칙: 계측기번호는 중복 409·저장한 뒤 바꿀 수 없음 409(규칙 ②), 교정 주기를 비우면 종류의 기본값(3.4절), 측정 범위·단위 필수.
  마지막 교정일·차기 교정일·성적서번호·유효상태·상태는 회색이고 교정 기록 승인·처리 버튼이 바꾼다.
- 권한: 화면 읽고쓰기(8.1절) + 기능 `CL.GAUGE.EDIT`(저장·[사용중지]·[사용 재개]·[폐기], 8.2절) + 쓰기 공장(8.3절). 조회는 읽기 공장만.
- [라벨 출력]은 고른 계측기의 라벨 내용(계측기번호·이름·차기 교정일, QR 값 = 계측기번호)을 `result.labels`로 준다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...sy.services import code
from .. import calib_services as cs
from ..models import ClGauge
from ._common import SELF_PARTNER, gauge_cond, need_read_plant, need_write_plant, plant_cond, require_func, truth

PID = "05-13"
FUNC = "CL.GAUGE.EDIT"

COLS = [
    F("gauge_seq", "계측기", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("gauge_no", "계측기번호", required=True, key_edit=True, width=110),
    F("gauge_name", "이름", required=True, width=160),
    F("gauge_kind", "종류", "code", major="5525", required=True, width=110),
    F("maker", "제조사", width=90),
    F("model", "모델", width=90),
    F("serial_no", "제조번호", width=100),
    F("range_min", "측정 범위 최소", "qty", required=True, width=90),
    F("range_max", "측정 범위 최대", "qty", required=True, width=90),
    F("unit_name", "단위", required=True, width=60),
    F("accuracy_text", "분해능·정확도", width=100),
    F("wc_seq", "위치 워크센터", "help", help="wc", help_ctx=["plant_seq"], width=110),
    F("owner_cust_seq", "소유 협력사", "help", help="cust", width=110),
    F("cycle_months", "교정 주기(개월)", "int", width=90),
    F("calib_date", "마지막 교정일", "date", readonly=True, width=100),
    F("due_date", "차기 교정일", "date", readonly=True, width=100),
    F("cert_no", "성적서번호", readonly=True, width=110),
    F("valid_state", "유효상태", "code", major="5528", readonly=True, width=80),
    F("status", "상태", "code", major="5526", readonly=True, width=80),
    F("remark", "비고", width=160),
    F("updated_at", "최종작업일시", "datetime", readonly=True, width=140),
]
EDIT_FIELDS = [c.name for c in COLS if not c.readonly and not c.hidden and c.name not in ("gauge_no",)]


def row_of(g: ClGauge) -> dict:
    return {c.name: getattr(g, c.name, None) for c in COLS}


@screen(PID)
class GaugeScreen(Screen):
    module = "cl"
    name = "계측기등록"
    kind = "입력"
    buttons = ["new", "query", "save"]
    cond = [
        plant_cond(required=True),
        F("gauge_kind", "계측기종류", "code", major="5525"),
        F("status", "상태", "code", major="5526"),
        F("valid_state", "유효상태", "code", major="5528"),
        F("wc_seq", "위치", "help", help="wc", help_ctx=["plant_seq"]),
        F("owner_kind", "소유", "select", options=SELF_PARTNER),
    ]
    sheets = [Sheet(id="gauge", label="계측기", key=["gauge_seq"], columns=COLS, row_delete=False)]
    actions = [
        Action(id="stop", label="사용중지", scope="rows", action_cd=FUNC, ask="고른 계측기를 사용중지로 바꿉니다. 계속할까요?"),
        Action(id="resume", label="사용 재개", scope="rows", action_cd=FUNC),
        Action(id="discard", label="폐기", scope="rows", action_cd=FUNC, ask="폐기한 계측기는 되돌릴 수 없습니다. 계속할까요?"),
        Action(id="label", label="라벨 출력", need="read", scope="rows"),
    ]
    jumps = [
        Jump(id="to_calib", label="교정기록", target="05-14", **{"from": "gauge"}),
        Jump(id="to_status", label="계측기교정현황", target="05-15", **{"from": "gauge"}),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        q = select(ClGauge).where(ClGauge.plant_seq == plant).order_by(ClGauge.gauge_no)
        for name in ("gauge_kind", "status", "valid_state", "wc_seq"):
            if cond.get(name):
                q = q.where(getattr(ClGauge, name) == cond[name])
        if cond.get("owner_kind") == "own":
            q = q.where(ClGauge.owner_cust_seq.is_(None))
        elif cond.get("owner_kind") == "partner":
            q = q.where(ClGauge.owner_cust_seq.is_not(None))
        rows = [row_of(g) for g in s.scalars(q)]
        for f, k in (("wc_seq", "wc"), ("owner_cust_seq", "cust")):
            fill_help(s, rows, f, k)
        return {"head": None, "sheets": {"gauge": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [r for r in sheets.get("gauge", []) if r.get("_state") in ("A", "U")]
        if not rows:
            return {"key": None, "message": "저장할 내용이 없습니다."}
        require_func(ctx, FUNC, "계측기를 저장할")
        errs = Errors()
        for i, r in enumerate(rows):
            if r["_state"] == "A" and not r.get("plant_seq"):
                errs.add("gauge", i, "gauge_no", "조회조건의 공장을 고른 뒤 새 줄을 넣으십시오.")
        errs.raise_if_any()
        key = None
        for i, r in enumerate(rows):
            more = {k: r.get(k) or None for k in ("maker", "model", "serial_no", "accuracy_text", "wc_seq", "owner_cust_seq", "remark")}
            if r["_state"] == "A":
                need_write_plant(ctx, r["plant_seq"])
                g = cs.gauge_register(r["plant_seq"], r.get("gauge_no"), r.get("gauge_name") or "", r.get("gauge_kind"), r.get("range_min"),
                                      r.get("range_max"), r.get("unit_name") or "", cycle_months=r.get("cycle_months"), block="gauge", row=i,
                                      session=s, **more)
            else:
                g = s.get(ClGauge, r.get("gauge_seq")) if r.get("gauge_seq") else None
                if g is None:
                    raise NotFound("이미 지워졌거나 없는 계측기입니다. 다시 조회하십시오.")
                need_write_plant(ctx, g.plant_seq)
                check_updated_at(g, r.get("updated_at"))
                fields = {k: r.get(k) for k in ("gauge_name", "gauge_kind", "range_min", "range_max", "unit_name", "cycle_months")}
                cs.gauge_update(g.gauge_seq, block="gauge", row=i, session=s, gauge_no=r.get("gauge_no"), **fields, **more)
            key = {"plant_seq": g.plant_seq}
        return {"key": key, "message": f"저장했습니다({len(rows)}건)."}

    # ---------- 처리 버튼 ----------
    def _gauges(self, ctx: ScreenContext, rows: list[dict], write: bool) -> list[ClGauge]:
        if not rows:
            raise Invalid("계측기를 고르십시오.")
        out = []
        for r in rows:
            g = ctx.session.get(ClGauge, r.get("gauge_seq")) if r.get("gauge_seq") else None
            if g is None:
                raise NotFound("이미 지워졌거나 없는 계측기입니다. 다시 조회하십시오.")
            (need_write_plant if write else need_read_plant)(ctx, g.plant_seq)
            out.append(g)
        return out

    def _set(self, ctx: ScreenContext, rows: list[dict], to: str, done: str) -> dict:
        gs = self._gauges(ctx, rows, True)
        for g in gs:
            cs.gauge_set_status(g.gauge_seq, to, session=ctx.session)
        return {"message": f"{len(gs)}건을 {done}"}

    def action_stop(self, ctx, key, rows, params) -> dict:
        return self._set(ctx, rows, "사용중지", "사용중지로 바꿨습니다.")

    def action_resume(self, ctx, key, rows, params) -> dict:
        return self._set(ctx, rows, "사용", "사용으로 되돌렸습니다.")

    def action_discard(self, ctx, key, rows, params) -> dict:
        return self._set(ctx, rows, "폐기", "폐기했습니다.")

    def action_label(self, ctx, key, rows, params) -> dict:
        gs = self._gauges(ctx, rows, False)
        return {"message": f"라벨 {len(gs)}장", "result": {"labels": [cs.gauge_label(g) for g in gs]}}

    # ---------- Jump ----------
    def _jump(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        g = self._gauges(ctx, rows[:1], False)[0]
        return {"cond": gauge_cond(ctx, g)}

    def jump_to_calib(self, ctx, rows) -> dict:
        return self._jump(ctx, rows)

    def jump_to_status(self, ctx, rows) -> dict:
        return self._jump(ctx, rows)
