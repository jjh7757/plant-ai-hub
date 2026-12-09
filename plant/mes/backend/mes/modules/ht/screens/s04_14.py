"""04-14 PWHT차지 (MES 04 5.22절, 7.14절, 6.7절, 8.1·8.2절). 폴더 `[MES] 용접관리`, 화면 예외 `FOREMAN`·`PRODCTL` RW.

- 머리 = 차지(`ht_charge`) 한 건. 탭 [장입 목록]·[목표 조건]·[열전대]·[차트 판독]·[판정]·[기록] + 첨부(차트 파일, 머리의 `attach_group_seq` = `chart_attach_group_seq`).
- 버튼: 신규·조회·저장·삭제(계획만), [목표 다시 계산]·[차트 판독 저장]·[판정]·[취소], Jump [PWHT차지조회](04-15). 더한 버튼: [부적합번호 연결]
  (불합격 차지에 05가 돌려준 부적합번호를 두는 자리. 05 `ncr_create` 창이 아직 없다).
- 저장(계획·장입 행·열전대·판독 칸)은 기능 `HT.CHARGE.EDIT`(`FOREMAN`은 장입 행의 작업지시 작업반 반장일 때만), [판정]은 `HT.CHARGE.JUDGE`(판독을 넣은 사람은 안 됨).
- 규칙은 `ht/charge_services.py`가 지킨다(7.14절). 이 파일은 화면 값을 처리 입력으로 옮기고 조회 결과를 시트 모양으로 만든다.
- 상태에 따라 고칠 수 있는 칸이 다르다: 계획(전부) → 장입(장입 안 된 행·열전대) → 가열(열전대 위치) → 출로·판정대기(판독 칸·열전대 판독값) → 판정 뒤 잠금(409).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...md.models import MdPlant, MdWorker
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, read_plants
from ...md.screens._doc_common import user_labels
from ...pp.models import PpResult
from ...sy.models import SyPopTerminal
from ...sy.services import has_func
from ...wo.models import WoWorkorder
from ...wo.services import wo_get
from .. import charge_services as cs
from ..models import HtCharge, HtChargeItem, HtChargeLog

PID = "04-14"

HEAD = [
    F("charge_seq", "차지", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("attach_group_seq", "차트 파일", "int", hidden=True),
    F("charge_no", "차지번호", readonly=True),
    F("ht_kind", "열처리구분", "code", major="4515", required=True),
    F("plan_load_at", "계획 장입 일시", "datetime", required=True),
    F("furnace_gauge_no", "열처리로 계측기 번호", required=True),
    F("furnace_state", "열처리로 교정", readonly=True, width=2),
    F("recorder_gauge_no", "기록계 계측기 번호", required=True),
    F("recorder_state", "기록계 교정", readonly=True, width=2),
    F("procedure_ref", "열처리 지시(지시서 번호·WPS)", width=3),
    F("status", "상태", "code", major="4514", readonly=True),
    F("sec_grade", "등급", "code", major="1511", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
    # 탭 [목표 조건]
    F("tgt_temp_min_c", "유지 온도 하한(°C)", "int", readonly=True),
    F("tgt_temp_max_c", "유지 온도 상한(°C)", "int", readonly=True),
    F("tgt_hold_min", "최소 유지(분)", "int", readonly=True),
    F("tgt_rate_from_c", "속도 제한 적용 온도(°C)", "int", readonly=True),
    F("tgt_heat_rate_max", "승온 속도 상한(°C/h)", "int", readonly=True),
    F("tgt_cool_rate_max", "냉각 속도 상한(°C/h)", "int", readonly=True),
    F("tgt_load_max_c", "장입·출로 온도 상한(°C)", "int", readonly=True),
    # 탭 [차트 판독]
    F("heat_start_at", "가열 시작", "datetime", readonly=True),
    F("hold_start_at", "유지 시작", "datetime"),
    F("hold_end_at", "유지 끝", "datetime"),
    F("act_hold_min", "유지 시간(분)", "int", readonly=True),
    F("act_temp_min_c", "유지 구간 최저(°C)", "int", readonly=True),
    F("act_temp_max_c", "유지 구간 최고(°C)", "int", readonly=True),
    F("act_heat_rate_max", "최대 승온 속도(°C/h)", "int"),
    F("act_cool_rate_max", "최대 냉각 속도(°C/h)", "int"),
    F("auto_ok", "자동 대조 모두 적합", "check", readonly=True),
    F("auto_detail", "자동 대조 결과", "textarea", readonly=True, width=6),
    F("chart_by_nm", "판독 입력한 사람", readonly=True),
    F("chart_at", "판독 입력 일시", "datetime", readonly=True),
    # 탭 [판정]
    F("judged_by_nm", "검토한 사람", readonly=True),
    F("judge", "판정", "code", major="6034", readonly=True),
    F("judged_at", "판정 일시", "datetime", readonly=True),
    F("judge_note", "판정 메모", "textarea", readonly=True, width=6),
    F("ncr_no", "부적합번호", readonly=True),
]
TARGET_FIELDS = ["tgt_temp_min_c", "tgt_temp_max_c", "tgt_hold_min", "tgt_rate_from_c", "tgt_heat_rate_max", "tgt_cool_rate_max", "tgt_load_max_c"]
CHART_FIELDS = ["heat_start_at", "hold_start_at", "hold_end_at", "act_hold_min", "act_temp_min_c", "act_temp_max_c", "act_heat_rate_max",
                "act_cool_rate_max", "auto_ok", "auto_detail", "chart_by_nm", "chart_at"]
JUDGE_FIELDS = ["judged_by_nm", "judge", "judged_at", "judge_note", "ncr_no"]

ITEM_COLS = [
    F("ci_seq", "장입 행", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("line_no", "순번", "int", readonly=True, width=50),
    F("erp_wo_no", "작업지시", required=True, width=120),
    F("wo_status", "진행 상태", "code", major="2501", readonly=True, width=70),
    F("item_name", "품목", readonly=True, width=170),
    F("joint_no", "이음(국부)", width=110),
    F("position", "노 안 위치", width=100),
    F("loaded_at", "장입 시각", "datetime", readonly=True, width=130),
    F("loaded_by_nm", "장입한 사람", readonly=True, width=80),
    F("load_temp_c", "장입 온도(°C)", "int", readonly=True, width=80),
    F("unloaded_at", "출로 시각", "datetime", readonly=True, width=130),
    F("unloaded_by_nm", "출로한 사람", readonly=True, width=80),
    F("unload_temp_c", "출로 온도(°C)", "int", readonly=True, width=80),
]
COMBO_COLS = [
    F("combo_seq", "조합", "int", hidden=True),
    F("wps_no", "WPS 번호", readonly=True, width=120),
    F("rev_no", "Rev", readonly=True, width=50),
    F("combo_no", "조합 번호", "int", readonly=True, width=70),
    F("joint_count", "이음 수", "int", readonly=True, width=60),
    F("tgt_temp_min_c", "하한(°C)", "int", readonly=True, width=70),
    F("tgt_temp_max_c", "상한(°C)", "int", readonly=True, width=70),
    F("tgt_hold_min", "유지(분)", "int", readonly=True, width=70),
    F("tgt_rate_from_c", "속도 제한 온도", "int", readonly=True, width=90),
    F("tgt_heat_rate_max", "승온 상한", "int", readonly=True, width=70),
    F("tgt_cool_rate_max", "냉각 상한", "int", readonly=True, width=70),
    F("tgt_load_max_c", "장입·출로 상한", "int", readonly=True, width=90),
    F("strictest", "가장 엄한 항목", readonly=True, width=240),
]
TC_COLS = [
    F("tc_seq", "열전대", "int", hidden=True),
    F("tc_no", "열전대 번호", required=True, width=90),
    F("channel", "기록계 채널", width=90),
    F("location", "붙인 위치", required=True, width=200),
    F("ci_line_no", "붙인 품목(장입 순번)", "int", width=110),
    F("item_nm", "붙인 품목", readonly=True, width=170),
    F("hold_min_c", "유지 구간 최저(°C)", "int", width=110),
    F("hold_max_c", "유지 구간 최고(°C)", "int", width=110),
]
LOG_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("at", "일시", "datetime", readonly=True, width=140),
    F("event", "사건", "code", major="4524", readonly=True, width=80),
    F("by_nm", "한 사람", readonly=True, width=90),
    F("result_no", "실적번호", readonly=True, width=120),
    F("term_no", "단말", readonly=True, width=100),
    F("detail", "내용", readonly=True, width=420),
]

JUDGE_OPTIONS = [{"value": "합격", "label": "합격"}, {"value": "불합격", "label": "불합격"}]


def _gauge_text(g: dict) -> str:
    if g["valid"] is None:
        return g["message"] or "확인 전"
    if g["valid"]:
        return f"유효 ~{g['due_date']}" if g.get("due_date") else "유효"
    return g["message"] or "교정 만료"


@screen(PID)
class ChargeScreen(Screen):
    module = "ht"
    name = "PWHT차지"
    kind = "입력"
    actions = [
        Action(id="recalc", label="목표 다시 계산", scope="doc", action_cd=cs.FN_EDIT,
               ask="지금의 WPS 조합 값으로 목표 조건을 다시 계산하시겠습니까?"),
        Action(id="chart_commit", label="차트 판독 저장", scope="doc", action_cd=cs.FN_EDIT,
               ask="차트 판독을 저장하고 판정대기로 넘기시겠습니까? (먼저 [저장]으로 판독 칸을 저장하십시오)"),
        Action(id="judge", label="판정", scope="doc", action_cd=cs.FN_JUDGE, params=[
            F("judge", "판정", "select", required=True, options=JUDGE_OPTIONS),
            F("judge_note", "판정 메모", "textarea"),
            F("reason", "사유(자동 대조가 부적합인데 합격일 때 필수)", "textarea"),
            F("ncr_no", "부적합번호(불합격이면 05가 돌려준 번호)")]),
        Action(id="link_ncr", label="부적합번호 연결", scope="doc", action_cd=cs.FN_JUDGE,
               params=[F("ncr_no", "부적합번호", required=True)]),
        Action(id="cancel", label="취소", scope="doc", action_cd=cs.FN_EDIT, ask="차지를 취소하시겠습니까?",
               params=[F("reason", "취소 사유", "textarea", required=True)]),
    ]
    jumps = [Jump(id="to_list", label="PWHT차지조회", target="04-15", **{"from": "head"})]
    cond = [
        plant_cond(),
        F("charge_no", "차지번호"),
        F("status", "상태", "code", major="4514"),
        F("plan_date_from", "계획일(부터)", "date"),
        F("plan_date_to", "계획일(까지)", "date"),
        F("erp_wo_no", "작업지시번호"),
        F("item_seq", "품목", "help", help="item"),
    ]
    head = Head(key=["charge_seq"], fields=HEAD)
    tabs = [
        Tab(id="items", label="장입 목록", blocks=["items"]),
        Tab(id="target", label="목표 조건", blocks=["combos"], head_fields=TARGET_FIELDS),
        Tab(id="tcs", label="열전대", blocks=["tcs"]),
        Tab(id="chart", label="차트 판독", blocks=[], head_fields=CHART_FIELDS),
        Tab(id="judge", label="판정", blocks=[], head_fields=JUDGE_FIELDS),
        Tab(id="log", label="기록", blocks=["logs"]),
    ]
    sheets = [
        Sheet(id="items", label="장입 목록", key=["ci_seq"], columns=ITEM_COLS),
        Sheet(id="combos", label="WPS 조합별 목표", key=["combo_seq"], columns=COMBO_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="tcs", label="열전대", key=["tc_seq"], columns=TC_COLS),
        Sheet(id="logs", label="차지 기록", key=["log_seq"], columns=LOG_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("ht_charge", "charge_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond["plant_seq"])
        ch = None
        if key and key.get("charge_seq"):
            ch = s.get(HtCharge, int(key["charge_seq"]))
            if ch is None:
                raise NotFound("차지가 없습니다. 다시 조회하십시오.")
            need_read_plant(ctx, ch.plant_seq)
        else:
            q = select(HtCharge).where(HtCharge.plant_seq == cond["plant_seq"])
            if cond.get("charge_no"):
                q = q.where(HtCharge.charge_no.contains(str(cond["charge_no"]).strip()))
            if cond.get("status"):
                q = q.where(HtCharge.status == cond["status"])
            if cond.get("plan_date_from"):
                q = q.where(HtCharge.plan_load_at >= datetime.combine(cond["plan_date_from"], time.min))
            if cond.get("plan_date_to"):
                q = q.where(HtCharge.plan_load_at < datetime.combine(cond["plan_date_to"] + timedelta(days=1), time.min))
            item_cond = []
            if cond.get("item_seq"):
                item_cond.append(HtChargeItem.item_seq == int(cond["item_seq"]))
            if cond.get("erp_wo_no"):
                item_cond.append(HtChargeItem.wo_seq.in_(select(WoWorkorder.wo_seq).where(
                    WoWorkorder.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))))
            if item_cond:
                q = q.where(HtCharge.charge_seq.in_(select(HtChargeItem.charge_seq).where(*item_cond)))
            ch = s.scalars(q.order_by(HtCharge.plan_load_at.desc(), HtCharge.charge_seq.desc())).first()
        if ch is None:
            return {"head": None, "sheets": {"items": {"rows": []}, "combos": {"rows": []}, "tcs": {"rows": []}, "logs": {"rows": []}}}
        return self._one(ctx, ch)

    def _one(self, ctx: ScreenContext, ch: HtCharge) -> dict:
        s = ctx.session
        v = cs.charge_view(ch, session=s)
        who = user_labels(s, {ch.chart_by, ch.judged_by})
        head = {k: v.get(k) for k in [f.name for f in HEAD] if k in v}
        head.update(attach_group_seq=ch.chart_attach_group_seq, furnace_state=_gauge_text(v["furnace"]), recorder_state=_gauge_text(v["recorder"]),
                    chart_by_nm=who.get(ch.chart_by), judged_by_nm=who.get(ch.judged_by))
        t = cs.calc_target(v["ht_kind_name"], [{"wo_seq": i["wo_seq"], "item_seq": i["item_seq"], "joint_seq": i["joint_seq"]} for i in v["items"]],
                           session=s)
        combos = [{k: c.get(k) for k in [f.name for f in COMBO_COLS]} for c in t["combos"]]
        return {"head": head, "sheets": {"items": {"rows": v["items"]}, "combos": {"rows": combos}, "tcs": {"rows": v["tcs"]},
                                         "logs": {"rows": self._logs(s, ch)}}}

    @staticmethod
    def _logs(s, ch: HtCharge) -> list[dict]:
        logs = list(s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == ch.charge_seq).order_by(HtChargeLog.log_seq.desc())))
        users = user_labels(s, {x.by_user for x in logs})
        workers = {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_({x.by_worker for x in logs if x.by_worker} or {-1})))}
        results = {r.result_seq: r.result_no for r in s.scalars(select(PpResult).where(PpResult.result_seq.in_({x.result_seq for x in logs if x.result_seq} or {-1})))}
        terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.term_seq.in_({x.term_seq for x in logs if x.term_seq} or {-1})))}
        return [{"log_seq": x.log_seq, "at": x.at, "event": x.event, "by_nm": users.get(x.by_user) or workers.get(x.by_worker),
                 "result_no": results.get(x.result_seq), "term_no": terms.get(x.term_seq), "detail": x.detail} for x in logs]

    # ---------------------------------------------------------------- 저장
    def _need_edit(self, ctx: ScreenContext, wo_seqs: list[int]) -> None:
        s = ctx.session
        if not has_func(ctx.user, cs.FN_EDIT, session=s):
            raise Forbidden(f"차지 계획 권한({cs.FN_EDIT})이 없습니다.")
        if not cs.can_edit_charge(ctx.user, wo_seqs, session=s):
            raise Forbidden("열처리 작업반 반장은 자기 작업반의 작업지시가 실린 차지만 고칠 수 있습니다.")

    def _wo_seqs(self, s, ch: HtCharge | None, rows: list[dict]) -> list[int]:
        out = [i.wo_seq for i in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq))] if ch is not None else []
        for r in rows:
            if r.get("_state") in ("A", "U"):
                key = (r.get("erp_wo_no") or "").strip()
                w = wo_get(key, session=s) if key else (wo_get(int(r["wo_seq"]), session=s) if r.get("wo_seq") else None)
                if w:
                    out.append(w["wo_seq"])
        return out

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        items = sheets.get("items", [])
        tcs = sheets.get("tcs", [])
        ch = None
        if head.get("charge_seq"):
            ch = s.get(HtCharge, int(head["charge_seq"]))
            if ch is None:
                raise NotFound("차지가 없습니다. 다시 조회하십시오.")
            need_write_plant(ctx, ch.plant_seq, "차지 저장")
            check_updated_at(ch, head.get("updated_at"))
        else:
            if not head.get("plant_seq"):
                raise Invalid("공장을 먼저 고르십시오(조회조건).")
            need_write_plant(ctx, int(head["plant_seq"]), "차지 저장")
        self._need_edit(ctx, self._wo_seqs(s, ch, items))
        ch, warnings = cs.charge_save(head, items, tcs, charge_seq=ch.charge_seq if ch else None, by_user=ctx.user.user_seq, session=s)
        msg = f"저장했습니다. 차지번호 {ch.charge_no}"
        if warnings:
            msg += " (경고: " + ", ".join(warnings) + ")"
        return {"key": {"charge_seq": ch.charge_seq}, "message": msg}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        ch = s.get(HtCharge, int(key.get("charge_seq") or 0))
        if ch is None:
            raise NotFound("차지가 없습니다.")
        need_write_plant(ctx, ch.plant_seq, "차지 삭제")
        self._need_edit(ctx, self._wo_seqs(s, ch, []))
        no = cs.charge_delete(ch.charge_seq, by_user=ctx.user.user_seq, session=s)
        return {"message": f"차지 {no}를 삭제했습니다."}

    # ---------------------------------------------------------------- 처리 버튼
    def _target(self, ctx: ScreenContext, key: dict | None, *, edit: bool = True) -> HtCharge:
        s = ctx.session
        ch = s.get(HtCharge, int((key or {}).get("charge_seq") or 0))
        if ch is None:
            raise NotFound("차지를 먼저 조회하십시오.")
        need_write_plant(ctx, ch.plant_seq, "차지 처리")
        if edit:
            self._need_edit(ctx, self._wo_seqs(s, ch, []))
        return ch

    @staticmethod
    def _open(ch: HtCharge, message: str, **extra) -> dict:
        return {"message": message, "open": {"program_id": PID, "key": {"charge_seq": ch.charge_seq}}, **extra}

    def action_recalc(self, ctx: ScreenContext, key, rows, params) -> dict:
        ch = self._target(ctx, key)
        ch, t = cs.charge_recalc(ch.charge_seq, by_user=ctx.user.user_seq, session=ctx.session)
        msg = "목표 조건을 다시 계산했습니다."
        if t["warnings"]:
            msg += " (경고: " + ", ".join(t["warnings"]) + ")"
        return self._open(ch, msg)

    def action_chart_commit(self, ctx: ScreenContext, key, rows, params) -> dict:
        ch = self._target(ctx, key)
        r = cs.charge_chart_commit(ch.charge_seq, by_user=ctx.user.user_seq, session=ctx.session)
        return self._open(ch, r["message"], result=r)

    def action_judge(self, ctx: ScreenContext, key, rows, params) -> dict:
        ch = self._target(ctx, key, edit=False)
        r = cs.charge_judge(ch.charge_seq, params["judge"], by_user=ctx.user.user_seq, note=params.get("judge_note"),
                            reason=params.get("reason"), ncr_no=params.get("ncr_no"), session=ctx.session)
        return self._open(ch, r["message"], result=r)

    def action_link_ncr(self, ctx: ScreenContext, key, rows, params) -> dict:
        ch = self._target(ctx, key, edit=False)
        cs.charge_link_ncr(ch.charge_seq, params["ncr_no"], by_user=ctx.user.user_seq, session=ctx.session)
        return self._open(ch, f"부적합번호 {params['ncr_no']}를 연결했습니다.")

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        ch = self._target(ctx, key)
        cs.charge_cancel(ch.charge_seq, params["reason"], by_user=ctx.user.user_seq, session=ctx.session)
        return self._open(ch, f"차지 {ch.charge_no}를 취소했습니다.")

    # ---------------------------------------------------------------- Jump
    def jump_to_list(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        h = rows[0] if rows else {}
        seq = h.get("plant_seq") or (read_plants(ctx)[0] if read_plants(ctx) else None)
        if not seq:
            return {"program_id": "04-15", "cond": {}}
        need_read_plant(ctx, int(seq))
        p = ctx.session.get(MdPlant, int(seq))
        return {"program_id": "04-15", "cond": {"plant_seq": p.plant_seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name,
                                                  **({"furnace_gauge_no": h["furnace_gauge_no"]} if h.get("furnace_gauge_no") else {})}}
