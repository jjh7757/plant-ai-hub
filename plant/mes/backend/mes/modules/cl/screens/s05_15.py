"""05-15 계측기교정현황 (MES 05 5.23절, 6.7절 `cl_oot`·`cl_oot_item`, 7.16절, 8.1~8.3절).

- 처리 화면. 위 시트 `gauges` = 기준일의 계측기 현황(차기 교정일·남은 일수·유효상태·마지막 사용), 아래 시트 `impact` = 고른 계측기의 영향 조회.
  위 시트의 행을 고르면(`key={gauge_seq}`, `from="gauges"`) 아래 시트만 다시 준다(규격 2.6절 위 시트 → 아래 시트).
- 유효상태는 **기준일** 기준으로 다시 계산한 값이다(저장된 값이 아니다). `30일 안 만료`는 남은 일수가 `cl.warn_days` 이하이거나 이미 만료한 것, `조사 중만`은 `조사중` 영향 조사가 있는 계측기.
- 영향 조회 기본 기간: 열린(`조사중`) 조사가 있으면 그 조사의 기간과 행(조치 포함), 없으면 이미 만료한 계측기는 `차기 교정일 다음 날 ~ 기준일`,
  교정 전 이탈인 마지막 교정이면 `앞 교정일 ~ 이번 교정일`(7.16절). [영향 조회]로 기간을 바꾼다(`open` 응답의 키에 `use_from`·`use_to`).
- 다른 화면(06-01 정추적의 계측기 시작, 05-13·05-14)이 `gauge_no`(+ `use_from`·`use_to`) 조회조건으로 열면 그 계측기와 기간의 영향 조회가 바로 나온다(규칙 ②).
- [조사 기록]·[부적합 발행]: 기능 `CL.OOT`(품질책임자, 규칙 ①). 고른 영향 조회 행의 조치를 정하고 판단 근거를 남긴다. 부적합·재검사의 후속 처리는
  `calib_services.register_oot_followup`으로 등록된 것이 있어야 부적합·검사 요청이 열린다(없으면 조치만 기록하고 메시지로 알린다).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...sy.services import code, env_int
from .. import calib_services as cs
from ..models import ClCalib, ClGauge, ClOot, ClOotItem
from ._common import gauge_cond, need_read_plant, need_write_plant, plant_cond, truth

PID = "05-15"
FUNC = "CL.OOT"
ACTION_OPTIONS = [{"value": a, "label": a} for a in cs.ACTIONS]

GAUGE_COLS = [
    F("gauge_seq", "계측기", "int", hidden=True),
    F("gauge_no", "계측기번호", readonly=True, width=100),
    F("gauge_name", "이름", readonly=True, width=150),
    F("gauge_kind", "종류", "code", major="5525", readonly=True, width=100),
    F("wc_seq", "위치", "help", help="wc", readonly=True, width=110),
    F("due_date", "차기 교정일", "date", readonly=True, width=100),
    F("remain_days", "남은 일수", "int", readonly=True, width=80),
    F("valid_state", "유효상태", "code", major="5528", readonly=True, width=80),
    F("status", "상태", "code", major="5526", readonly=True, width=80),
    F("last_use", "마지막 사용", "date", readonly=True, width=100),
    F("oot_open", "조사 중", "int", readonly=True, width=70),
]
IMPACT_COLS = [
    F("gauge_seq", "계측기", "int", hidden=True),
    F("src_kind", "구분", readonly=True, width=60),
    F("insp_seq", "검사", "int", hidden=True),
    F("insp_no", "검사번호", readonly=True, width=120),
    F("charge_seq", "차지", "int", hidden=True),
    F("charge_no", "PWHT 차지", readonly=True, width=100),
    F("use_date", "날짜", "date", readonly=True, width=90),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("item_seq", "품목", "help", help="item", readonly=True, width=140),
    F("unit_no", "호기", readonly=True, width=90),
    F("judge", "판정", "code", major="6034", readonly=True, width=70),
    F("action", "조치", readonly=True, width=70),
    F("oot_seq", "조사", "int", hidden=True),
]


@screen(PID)
class GaugeStatusScreen(Screen):
    module = "cl"
    name = "계측기교정현황"
    kind = "처리"
    buttons = ["query"]
    cond = [
        plant_cond(required=True),
        F("base_date", "기준일", "date", default="today"),
        F("gauge_kind", "종류", "code", major="5525"),
        F("valid_state", "유효상태", "code", major="5528"),
        F("soon", "30일 안 만료", "check"),
        F("investigating", "조사 중만", "check"),
    ]
    cond_more = [
        F("gauge_no", "계측기번호"),
        F("use_from", "사용 기간(부터)", "date"),
        F("use_to", "사용 기간(까지)", "date"),
    ]
    sheets = [
        Sheet(id="gauges", label="계측기", key=["gauge_seq"], columns=GAUGE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="impact", label="영향 조회", key=["gauge_seq", "use_date"], columns=IMPACT_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="impact", label="영향 조회", need="read", scope="doc", params=[F("use_from", "사용 기간(부터)", "date"),
                                                                                 F("use_to", "사용 기간(까지)", "date")]),
        Action(id="record", label="조사 기록", scope="rows", action_cd=FUNC, params=[
            F("action", "조치", "select", options=ACTION_OPTIONS, required=True), F("finding", "판단 근거", "textarea", required=True)]),
        Action(id="ncr", label="부적합 발행", scope="rows", action_cd=FUNC, params=[F("finding", "판단 근거", "textarea", required=True)]),
    ]
    jumps = [Jump(id="to_calib", label="교정기록", target="05-14", **{"from": "gauges"})]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        base = cond.get("base_date") or clock.today()
        if key and key.get("gauge_seq"):
            g = s.get(ClGauge, int(key["gauge_seq"]))
            if g is None:
                raise NotFound("계측기가 없습니다. 다시 조회하십시오.")
            need_read_plant(ctx, g.plant_seq)
            lo, hi = self._period(key.get("use_from") or cond.get("use_from"), key.get("use_to") or cond.get("use_to"))
            return {"head": None, "sheets": {"impact": {"rows": self._impact(s, g, base, lo, hi)}}}
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        warn = env_int("cl.warn_days", 30, session=s)
        q = select(ClGauge).where(ClGauge.plant_seq == plant).order_by(ClGauge.gauge_no)
        if cond.get("gauge_kind"):
            q = q.where(ClGauge.gauge_kind == cond["gauge_kind"])
        if cond.get("gauge_no"):
            q = q.where(ClGauge.gauge_no.contains(cond["gauge_no"].strip()))
        open_cnt = {g_seq: n for g_seq, n in s.execute(select(ClOot.gauge_seq, func.count()).where(
            ClOot.status == code("5530", "조사중", session=s)).group_by(ClOot.gauge_seq)).all()}
        rows = []
        for g in s.scalars(q):
            last = cs.last_approved(g.gauge_seq, s, upto=base)
            state = cs.calc_state(last, base, warn, s)
            due = last.due_date if last else None
            remain = (due - base).days if due else None
            if cond.get("valid_state") and code_name(cond["valid_state"], session=s) != state:
                continue
            if truth(cond.get("soon")) and not (remain is not None and remain <= warn):
                continue
            if truth(cond.get("investigating")) and not open_cnt.get(g.gauge_seq):
                continue
            rows.append({"gauge_seq": g.gauge_seq, "gauge_no": g.gauge_no, "gauge_name": g.gauge_name, "gauge_kind": g.gauge_kind,
                         "wc_seq": g.wc_seq, "due_date": due, "remain_days": remain, "valid_state": code("5528", state, session=s),
                         "status": g.status, "last_use": cs.gauge_last_use(g.gauge_no, session=s),
                         "oot_open": open_cnt.get(g.gauge_seq, 0)})
        fill_help(s, rows, "wc_seq", "wc")
        out = {"head": None, "sheets": {"gauges": {"rows": rows}}}
        if cond.get("gauge_no") and len(rows) == 1:  # 규칙 ②: 다른 화면에서 계측기번호(와 기간)로 열면 영향 조회를 바로 돌린다
            g = s.get(ClGauge, rows[0]["gauge_seq"])
            lo, hi = self._period(cond.get("use_from"), cond.get("use_to"))
            out["sheets"]["impact"] = {"rows": self._impact(s, g, base, lo, hi)}
        return out

    @staticmethod
    def _period(lo, hi) -> tuple[date | None, date | None]:
        def conv(v):
            return date.fromisoformat(v[:10]) if isinstance(v, str) and v else (v or None)

        return conv(lo), conv(hi)

    def _impact(self, s, g: ClGauge, base: date, lo: date | None, hi: date | None) -> list[dict]:
        return fill_help(s, self._impact_rows(s, g, base, lo, hi), "item_seq", "item")

    def _impact_rows(self, s, g: ClGauge, base: date, lo: date | None, hi: date | None) -> list[dict]:
        if lo is None and hi is None:
            o = cs.oot_open_for(g.gauge_seq, session=s)
            if o is not None:  # 열린 조사가 있으면 그 조사의 행(조치 포함)
                rows = [{"gauge_seq": g.gauge_seq, "oot_seq": o.oot_seq, **r} for r in self._oot_rows(s, o)]
                return rows
            lo, hi = self._default_period(s, g, base)
            if lo is None:
                return []
        lo, hi = lo or date(2000, 1, 1), hi or base
        return [{**r, "gauge_seq": g.gauge_seq, "oot_seq": None, "action": None} for r in cs.oot_impact(g.gauge_no, lo, hi, session=s)]

    def _oot_rows(self, s, o: ClOot) -> list[dict]:
        from ...wo.models import WoWorkorder
        from ...ht.models import HtCharge
        from ...qi.models import QiInsp

        out = []
        for it in s.scalars(select(ClOotItem).where(ClOotItem.oot_seq == o.oot_seq).order_by(ClOotItem.serl)):
            insp = s.get(QiInsp, it.insp_seq) if it.insp_seq else None
            ch = s.get(HtCharge, it.charge_seq) if it.charge_seq else None
            wo = s.get(WoWorkorder, it.wo_seq) if it.wo_seq else None
            out.append({"src_kind": it.src_kind, "insp_seq": it.insp_seq, "insp_no": insp.insp_no if insp else None, "charge_seq": it.charge_seq,
                        "charge_no": ch.charge_no if ch else None, "use_date": it.use_date, "wo_seq": it.wo_seq,
                        "wo_no": wo.erp_wo_no if wo else None, "item_seq": it.item_seq, "unit_no": it.unit_no,
                        "judge": insp.judge if insp else (ch.judge if ch else None), "action": it.action})
        return out

    def _default_period(self, s, g: ClGauge, base: date) -> tuple[date | None, date | None]:
        last = cs.last_approved(g.gauge_seq, s)
        if last is None:
            return None, None
        if last.due_date < base:  # 만료: 차기 교정일 다음 날 ~ 기준일
            return last.due_date + timedelta(days=1), base
        if not last.as_found_ok:  # 교정 이탈: 앞 교정일 ~ 이번 교정일
            prev = s.scalars(select(ClCalib).where(ClCalib.gauge_seq == g.gauge_seq, ClCalib.approved_by.is_not(None),
                                                   ClCalib.calib_seq != last.calib_seq, ClCalib.calib_date <= last.calib_date)
                             .order_by(ClCalib.calib_date.desc(), ClCalib.calib_seq.desc())).first()
            return (prev.calib_date if prev else min(g.created_at.date(), last.calib_date)), last.calib_date
        return None, None

    # ---------- 처리 버튼 ----------
    def _gauge(self, ctx: ScreenContext, key: dict | None, rows: list[dict] | None = None, *, write: bool = False) -> ClGauge:
        seq = (key or {}).get("gauge_seq") or ((rows or [{}])[0].get("gauge_seq"))
        g = ctx.session.get(ClGauge, int(seq)) if seq else None
        if g is None:
            raise Invalid("계측기를 먼저 고르십시오.")
        if write:
            need_write_plant(ctx, g.plant_seq, "영향 조사 기록")  # 조사를 만들고 후속 요청·부적합을 낳는 처리는 쓰기 범위
        else:
            need_read_plant(ctx, g.plant_seq)
        return g

    def action_impact(self, ctx, key, rows, params) -> dict:
        g = self._gauge(ctx, key)
        lo, hi = params.get("use_from"), params.get("use_to")
        if lo and hi and lo > hi:
            raise Invalid("사용 기간의 시작이 끝보다 늦습니다.")
        k: dict = {"gauge_seq": g.gauge_seq}
        if lo:
            k["use_from"] = lo.isoformat()
        if hi:
            k["use_to"] = hi.isoformat()
        n = len(self._impact(ctx.session, g, clock.today(), lo, hi))
        return {"message": f"영향 조회 {n}건", "open": {"program_id": PID, "key": k}}

    def _record(self, ctx: ScreenContext, rows: list[dict], action: str, finding: str) -> dict:
        if not rows:
            raise Invalid("조사할 행을 고르십시오.")
        g = self._gauge(ctx, None, rows, write=True)
        res = cs.oot_record_rows(g.gauge_seq, rows, action, finding, session=ctx.session)
        msg = f"{len(rows)}건의 조치를 '{action}'(으)로 기록했습니다. 조사 상태 {res['status']}"
        if res["undecided"]:
            msg += f"(정해지지 않은 행 {res['undecided']}건)"
        if res["pending_followups"]:
            msg += f". {action} 후속 처리가 연결되지 않아 사람이 이어서 해야 합니다(부적합관리·검사요청현황)."
        return {"message": msg, "open": {"program_id": PID, "key": {"gauge_seq": g.gauge_seq}}}

    def action_record(self, ctx, key, rows, params) -> dict:
        return self._record(ctx, rows, params["action"], params["finding"])

    def action_ncr(self, ctx, key, rows, params) -> dict:
        return self._record(ctx, rows, "부적합", params["finding"])

    # ---------- Jump ----------
    def jump_to_calib(self, ctx, rows) -> dict:
        g = self._gauge(ctx, None, rows)
        return {"cond": gauge_cond(ctx, g)}
