"""05-08 수압시험기록 (MES 05 5.16절, 7.9절, 6.5절 `qi_hydro`·`qi_hydro_step`). P05-06과 같은 처리(`hydro_services`)의 관리 화면판.

- 왼쪽 `recs` = 수압 기록(조건: 공장★, 시험일, 프로젝트, 호기, 품목, 판정), 오른쪽 = 머리(P05-06 칸) + 탭 [승압 단계]·[압력계]·[입회](연결된 입회확인 기록, 회색)·첨부.
- 저장: 머리 = `hydro_save`(압력계는 [압력계] 시트 전체), [승압 단계] 시트의 새 행 = `hydro_step`, 유지 시작·끝·누설은 머리 칸(`hold_from`·`hold_to`·`leak_yn`…)으로
  `hydro_hold`·`hydro_leak`.
- [확정] = `insp_confirm`(유지 시간 ≥ ITP 최소 유지, 압력계 수·유효), [정정] = `insp_correct`, [성적서] = 05-17 수압시험 성적서, [입회 기록] → 05-05.
"""

from __future__ import annotations

from plant_common.screen import Action, F, Head, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdItem
from .. import hydro_services as hy
from .. import insp_services as ins
from ..common import nm
from ..models import QiInsp
from ._insp_common import actor, base_cond, confirm_message, filter_insps, list_row, load_doc, report_url, wo_by_no

PID = "05-08"
FORM = ("수압시험",)

HEAD = [
    F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True), F("insp_date", "시험일", "date", default="today"),
    F("wo_no", "작업지시", required=True, key_edit=True), F("target_item_seq", "대상 품목", "help", help="item"), F("prod_lot_no", "생산 LotNo"),
    F("mawp_mpa", "설계압력(MAWP)", "qty", required=True), F("factor", "계수", "qty"), F("test_mpa", "시험 압력", "qty"),
    F("test_mpa_reason", "시험 압력 고친 사유"), F("medium", "매체", required=True), F("water_temp_c", "수온(°C)", "int", required=True),
    F("gauge_ratio_pct", "눈금 비율(%)", "rate", readonly=True), F("hold_from", "유지 시작 (YYYY-MM-DD HH:MM)"), F("hold_to", "유지 끝 (YYYY-MM-DD HH:MM)"),
    F("hold_min", "유지 시간(분)", "int", readonly=True), F("min_hold", "최소 유지(분)", "int", readonly=True), F("drop_mpa", "유지 중 강하", "qty"),
    F("visual_ok", "검사 압력 육안 이상 없음", "check"), F("leak_yn", "누설", "check"), F("leak_location", "누설 위치"),
    F("inspector_seq", "검사자", "help", help="worker"), F("judge", "판정", "code", major="6034", readonly=True),
    F("status", "상태", "code", major="5509", readonly=True), F("remark", "메모", "textarea", width=2), F("attach_group_seq", "첨부", "int", hidden=True),
]
STEP_COLS = [F("step_no", "단계", "int", readonly=True, width=45), F("at", "시각 (YYYY-MM-DD HH:MM)", width=130),
             F("pressure_mpa", "압력(MPa)", "qty", required=True, width=80), F("gauge1_mpa", "압력계 1", "qty", width=70),
             F("gauge2_mpa", "압력계 2", "qty", width=70), F("note", "메모", width=150)]
GAUGE_COLS = [F("gauge_no", "계측기번호", required=True, width=110), F("use_role", "쓰임", width=80), F("range_max", "최대 눈금", "qty", readonly=True, width=70),
              F("valid_at_use", "교정 유효", "check", readonly=True, width=60), F("due_date_at_use", "차기 교정일", "date", readonly=True, width=90)]
WIT_COLS = [F("insp_no", "검사번호", readonly=True, width=110), F("insp_party_name", "주체", readonly=True, width=80),
            F("witness_kind_name", "입회구분", readonly=True, width=60), F("status_name", "상태", readonly=True, width=60),
            F("judge_name", "판정", readonly=True, width=60), F("remark", "메모", readonly=True, width=200)]


def _t(v):
    return v.strftime("%Y-%m-%d %H:%M") if hasattr(v, "strftime") else v


@screen(PID)
class HydroScreen(Screen):
    module = "qi"
    name = "수압시험기록"
    kind = "처리"
    buttons = ["new", "query", "save", "delete"]
    cond = base_cond() + [F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("item_seq", "품목", "help", help="item"),
                          F("judge", "판정", "code", major="6034")]
    layout = Layout(left=["recs"], left_width=380)
    head = Head(key=["insp_seq"], fields=HEAD)
    tabs = [Tab(id="t_steps", label="승압 단계", blocks=["steps"]), Tab(id="t_gauges", label="압력계", blocks=["gauges"]),
            Tab(id="t_wit", label="입회", blocks=["witness"])]
    sheets = [
        Sheet(id="recs", label="수압 기록", key=["insp_seq"], columns=[
            F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True, width=110), F("insp_date", "시험일", "date", readonly=True, width=85),
            F("wo_no", "작업지시", readonly=True, width=100), F("judge", "판정", "code", major="6034", readonly=True, width=55),
            F("status", "상태", "code", major="5509", readonly=True, width=55)], editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="steps", label="승압 단계", key=["step_no"], columns=STEP_COLS, row_delete=False),
        Sheet(id="gauges", label="압력계", key=["gauge_no"], columns=GAUGE_COLS),
        Sheet(id="witness", label="입회확인 기록", key=["insp_no"], columns=WIT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("qi_insp", "insp_seq")
    actions = [
        Action(id="confirm", label="확정", scope="doc", ask="수압시험 기록을 확정하시겠습니까?"),
        Action(id="correct", label="정정", scope="doc", params=[F("reason", "정정 사유")]),
        Action(id="report", label="성적서", need="read", scope="doc"),
        Action(id="witness", label="입회 기록", need="read", scope="doc"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("insp_seq"):
            i = load_doc(ctx, key, form=FORM)
            v = hy.hydro_view(i.insp_seq, session=s)
            h = v["head"]
            it = s.get(MdItem, h.get("target_item_seq")) if h.get("target_item_seq") else None
            head = {k: h.get(k) for k in [f.name for f in HEAD] if k in h}
            head.update(hold_from=_t(h.get("hold_from")), hold_to=_t(h.get("hold_to")), target_item_no=it.item_no if it else None,
                        target_item_nm=it.item_name if it else None, inspector_nm=h.get("inspector_name"))
            steps = [{**x, "at": _t(x["at"])} for x in v["steps"]]
            return {"head": head, "sheets": {"steps": {"rows": steps}, "gauges": {"rows": v["gauges"]}, "witness": {"rows": v["witness"]}}}
        rows = []
        for i in filter_insps(ctx, cond, forms=FORM):
            if cond.get("item_seq"):
                from ..models import QiHydro

                h = s.get(QiHydro, i.insp_seq)
                if h is None or h.target_item_seq != int(cond["item_seq"]):
                    continue
            rows.append(list_row(i, s))
        return {"head": None, "sheets": {"recs": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        a = actor(ctx)
        data = {k: h.get(k) for k in ("insp_date", "target_item_seq", "prod_lot_no", "mawp_mpa", "factor", "test_mpa", "test_mpa_reason", "medium",
                                      "water_temp_c", "inspector_seq", "remark") if k in h}
        if h.get("insp_seq"):
            i = load_doc(ctx, h, form=FORM, write=True)
            data["insp_seq"] = i.insp_seq
            cur = {g["gauge_no"]: g for g in hy.hydro_view(i.insp_seq, session=s)["gauges"]}
        else:
            data["wo_seq"] = wo_by_no(ctx, h.get("wo_no")).wo_seq
            cur = {}
        if "gauges" in sheets or not h.get("insp_seq"):
            for r in sheets.get("gauges", []):
                if r.get("_state") == "D":
                    cur.pop(r.get("gauge_no"), None)
                elif r.get("gauge_no"):
                    cur[r["gauge_no"]] = {**cur.get(r["gauge_no"], {}), **r}
            data["gauges"] = [{"gauge_no": k, "use_role": v.get("use_role")} for k, v in cur.items()]
        out = hy.hydro_save(data, actor=a, session=s)
        k = out["head"]["insp_seq"]
        warns = list(out.get("warnings") or [])
        for r in sheets.get("steps", []):
            if r.get("_state") == "A":
                warns += hy.hydro_step(k, r, actor=a, session=s).get("warnings") or []
        v = hy.hydro_view(k, session=s)["head"]
        if h.get("hold_from") and _t(v.get("hold_from")) != h.get("hold_from"):
            hy.hydro_hold(k, {"action": "start", "at": h["hold_from"]}, actor=a, session=s)
        if h.get("hold_to") and _t(v.get("hold_to")) != h.get("hold_to"):
            hy.hydro_hold(k, {"action": "end", "at": h["hold_to"], "drop_mpa": h.get("drop_mpa")}, actor=a, session=s)
        if h.get("leak_yn") is not None and "leak_yn" in h:
            hy.hydro_leak(k, {"leak_yn": h.get("leak_yn") in (True, "1", "true"), "leak_location": h.get("leak_location"),
                              "visual_ok": h.get("visual_ok") in (True, "1", "true") if h.get("visual_ok") is not None else None,
                              "drop_mpa": h.get("drop_mpa")}, actor=a, session=s)
        return {"key": {"insp_seq": k}, "message": "저장했습니다." + (" " + " ".join(warns) if warns else "")}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        i = load_doc(ctx, key, form=FORM, write=True)
        ins.insp_delete(i.insp_seq, actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no}을(를) 지웠습니다."}

    def action_confirm(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM, write=True)
        out = ins.insp_confirm(i.insp_seq, actor=actor(ctx), session=ctx.session)
        return {"message": confirm_message(out), "open": {"program_id": PID, "key": {"insp_seq": i.insp_seq}}}

    def action_correct(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM, write=True)
        ins.insp_correct(i.insp_seq, (params or {}).get("reason"), actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no} 정정을 시작했습니다.", "open": {"program_id": PID, "key": {"insp_seq": i.insp_seq}}}

    def action_report(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM)
        return {"message": "수압시험 성적서를 엽니다.", "open_url": report_url(i.insp_seq)}

    def action_witness(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM)
        return {"message": "입회기록을 엽니다.", "open": {"program_id": "05-05", "key": {}}, "result": {"link_insp_no": i.insp_no}}
