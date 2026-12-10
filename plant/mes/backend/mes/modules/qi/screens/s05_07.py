"""05-07 비파괴검사결과 (MES 05 5.15절, 7.7·7.8절, 6.5절 `qi_nde`·`qi_nde_joint`). P05-04·P05-05와 같은 처리(`nde_services`)의 관리 화면판 — 사무실 판독실.

- 왼쪽 `recs` = 묶음 목록(조건: 공장★, 검사일, 방법, 작업지시, 이음번호, 판독자, 판독결과, ☐불합격 있는 묶음만), 오른쪽 = 머리(묶음 머리·조건 칸) + 시트 `joints`
  (P05-04 이음 목록 칸 + 영상 첨부 수, 04 요구 상태(회색)).
- [신규] 저장: 머리의 작업지시·방법과 시트의 이음(04 대상에서, 비우면 대상 모두)으로 `nde_batch_create`. 고쳐 저장: 머리 칸은 `nde_batch_update`,
  시트의 판독결과·불량유형·지시·크기·지시 수·메모가 바뀐 행은 `nde_reads`(QI.NDE.READ + 7.8절 자격), 필름·영상 번호·장수가 바뀐 행은 `nde_shots`.
- [묶음 확정]·[정정 확정] = `insp_confirm`, [정정] = `insp_correct`. [성적서] = 05-17 NDE 보고서. [부적합 발행] → 05-10(고른 불합격 이음).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, screen

from ...md.models import MdInspItem
from ...wo.models import WoWorkorder
from .. import insp_services as ins
from .. import nde_services as nde
from ..common import cd, nm
from ..models import QiInsp, QiNdeJoint
from ._insp_common import actor, base_cond, confirm_message, filter_insps, list_row, load_doc, report_url, wo_by_no

PID = "05-07"
FORM = ("비파괴검사",)

LIST = [
    F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True, width=110), F("insp_date", "검사일", "date", readonly=True, width=85),
    F("wo_no", "작업지시", readonly=True, width=100), F("method_cd", "방법", readonly=True, width=45), F("joint_range", "대상 이음", readonly=True, width=170),
    F("status", "상태", "code", major="5509", readonly=True, width=55), F("judge", "판정", "code", major="6034", readonly=True, width=55),
]
HEAD = [
    F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True), F("insp_date", "검사일", "date", default="today"),
    F("wo_no", "작업지시", required=True, key_edit=True), F("insp_item_seq", "방법", "help", help="qi_insp_item", required=True, key_edit=True),
    F("insp_party", "검사주체", "code", major="6032", readonly=True), F("std_text", "절차서"), F("technique", "기법"),
    F("gauge_no", "장비 계측기"), F("media_kind", "기록매체", "code", major="5513", required=True), F("extent_pct", "범위(%)", "rate", readonly=True),
    F("shoot_cust_seq", "촬영 협력사", "help", help="cust"), F("reader_seq", "판독자", "help", help="worker", readonly=True),
    F("reader_level", "판독 레벨", "code", major="5523", readonly=True), F("status", "상태", "code", major="5509", readonly=True),
    F("judge", "판정", "code", major="6034", readonly=True), F("remark", "메모", "textarea", width=2),
]
JOINT_COLS = [
    F("joint_seq", "이음", "int", hidden=True), F("joint_no", "이음번호", readonly=True, width=110), F("repair_rev", "차수", "int", readonly=True, width=45),
    F("stage", "시점", "code", major="4508", readonly=True, width=60), F("media_no", "필름·영상 번호", width=100), F("media_cnt", "장수", "int", width=45),
    F("shot_at", "촬영 일시", "datetime", readonly=True, width=120), F("files", "영상 첨부 수", "int", readonly=True, width=60),
    F("judge", "판독결과", "code", major="5514", width=70), F("defect_type_cd", "불량유형", width=70), F("ind_location", "지시 위치", width=110),
    F("ind_size_mm", "크기(mm)", "qty", width=60), F("ind_cnt", "지시 수", "int", width=50), F("read_by_name", "판독자", readonly=True, width=60),
    F("req_status_name", "04 요구 상태", readonly=True, width=80), F("note", "메모", width=120),
]
READ_KEYS = ("judge", "defect_type_cd", "ind_location", "ind_size_mm", "ind_cnt", "note")
SHOT_KEYS = ("media_no", "media_cnt")


def _joint_rows(i: QiInsp, s) -> list[dict]:
    from ...md.models import MdDefectType
    from ...wd.models import WdJointNde

    out = []
    v = nde.nde_batch_view(i.insp_seq, session=s)
    for j in v["joints"]:
        dt = s.get(MdDefectType, j["defect_type_seq"]) if j.get("defect_type_seq") else None
        req = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j["joint_seq"], WdJointNde.repair_rev == j["repair_rev"],
                                                 WdJointNde.insp_item_seq == v["head"]["insp_item_seq"])).first()
        out.append({**{k: j.get(k) for k in ("joint_seq", "joint_no", "repair_rev", "stage", "media_no", "media_cnt", "shot_at", "files", "judge",
                                              "ind_location", "ind_size_mm", "ind_cnt", "read_by_name", "note")},
                    "defect_type_cd": dt.defect_type_cd if dt else None, "req_status_name": nm(req.req_status, s) if req else None})
    return out


@screen(PID)
class NdeResultScreen(Screen):
    module = "qi"
    name = "비파괴검사결과"
    kind = "처리"
    buttons = ["new", "query", "save", "delete"]
    cond = base_cond() + [F("insp_item_seq", "방법", "help", help="qi_insp_item"), F("joint_no", "이음번호"), F("reader_seq", "판독자", "help", help="worker"),
                          F("read_judge", "판독결과", "code", major="5514"), F("fail_only", "불합격 있는 묶음만", "check")]
    layout = Layout(left=["recs"], left_width=420)
    head = Head(key=["insp_seq"], fields=HEAD)
    tabs = []
    sheets = [
        Sheet(id="recs", label="검사 묶음", key=["insp_seq"], columns=LIST, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="joints", label="이음", key=["joint_seq", "repair_rev"], columns=JOINT_COLS, row_add=True, row_delete=True),
    ]
    actions = [
        Action(id="confirm", label="묶음 확정", scope="doc", ask="묶음을 확정하고 04에 이음 판정을 반영하시겠습니까?"),
        Action(id="correct", label="정정", scope="doc", params=[F("reason", "정정 사유")]),
        Action(id="correct_confirm", label="정정 확정", scope="doc"),
        Action(id="report", label="성적서", need="read", scope="doc"),
        Action(id="ncr", label="부적합 발행", scope="rows"),
    ]
    jumps = [Jump(id="to_joints", label="이음현황조회", target="04-11", **{"from": "joints"}),
             Jump(id="to_ncr", label="부적합관리", target="05-10", **{"from": "head"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("insp_seq"):
            i = load_doc(ctx, key, form=FORM)
            v = nde.nde_batch_view(i.insp_seq, session=s)["head"]
            head = {k: v.get(k) for k in ("insp_seq", "insp_no", "insp_date", "wo_no", "insp_item_seq", "insp_party", "std_text", "technique",
                                          "gauge_no", "media_kind", "extent_pct", "shoot_cust_seq", "reader_seq", "reader_level", "status", "judge",
                                          "remark")}
            m = s.get(MdInspItem, v["insp_item_seq"])
            head.update(insp_item_cd=m.insp_item_cd if m else None, insp_item_nm=m.insp_item_name if m else None,
                        reader_nm=v.get("reader_name"))
            return {"head": head, "sheets": {"joints": {"rows": _joint_rows(i, s)}}}
        rows = []
        for i in filter_insps(ctx, cond, forms=FORM):
            v = nde.nde_batch_view(i.insp_seq, session=s)["head"]
            if cond.get("insp_item_seq") and v["insp_item_seq"] != int(cond["insp_item_seq"]):
                continue
            if cond.get("reader_seq") and v.get("reader_seq") != int(cond["reader_seq"]):
                continue
            q = select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq)
            js = list(s.scalars(q))
            if cond.get("joint_no") and not any(str(cond["joint_no"]).strip() in j.joint_no for j in js):
                continue
            if cond.get("read_judge") and not any(j.judge == cond["read_judge"] for j in js):
                continue
            if cond.get("fail_only") in (True, "1", "true") and not any(nm(j.judge, s) == "불합격" for j in js):
                continue
            rows.append({**list_row(i, s), "method_cd": v.get("method_cd"), "joint_range": v.get("joint_range")})
        return {"head": None, "sheets": {"recs": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        rows = sheets.get("joints", [])
        warnings: list[str] = []
        if not h.get("insp_seq"):
            w = wo_by_no(ctx, h.get("wo_no"))
            joints = [{"joint_seq": r["joint_seq"], "repair_rev": r.get("repair_rev")} for r in rows if r.get("joint_seq") and r.get("_state") != "D"]
            data = {k: h.get(k) for k in ("insp_item_seq", "std_text", "technique", "gauge_no", "media_kind", "extent_pct", "shoot_cust_seq", "insp_date")}
            data.update(wo_seq=w.wo_seq, joints=joints, all=not joints)
            out = nde.nde_batch_create(data, actor=actor(ctx), session=s)
            return {"key": {"insp_seq": out["head"]["insp_seq"]}, "message": "검사 묶음을 만들었습니다. " + " ".join(out.get("warnings") or [])}
        i = load_doc(ctx, h, form=FORM, write=True)
        ins.load(i.insp_seq, s)
        upd = {k: h.get(k) for k in ("std_text", "technique", "media_kind", "extent_pct", "shoot_cust_seq", "insp_date", "remark") if k in h}
        if "gauge_no" in h:
            upd["gauge_no"] = h.get("gauge_no")
        upd["remove_joints"] = [{"joint_seq": r["joint_seq"], "repair_rev": r.get("repair_rev")} for r in rows if r.get("_state") == "D"]
        upd["add_joints"] = [{"joint_seq": r["joint_seq"], "repair_rev": r.get("repair_rev")} for r in rows if r.get("_state") == "A" and r.get("joint_seq")]
        if nm(i.status, s) in ins.EDITABLE:
            warnings += nde.nde_batch_update(i.insp_seq, upd, actor=actor(ctx), session=s).get("warnings") or []
        shots = [r for r in rows if r.get("_state") == "U" and r.get("media_no")]
        if shots:
            nde.nde_shots(i.insp_seq, [{k: r.get(k) for k in ("joint_seq", "repair_rev", *SHOT_KEYS)} for r in shots], actor=actor(ctx), session=s)
        reads = [r for r in rows if r.get("_state") == "U" and r.get("judge") and nm(r.get("judge"), s) != "미판독"]
        if reads:
            nde.nde_reads(i.insp_seq, [{k: r.get(k) for k in ("joint_seq", "repair_rev", *READ_KEYS)} for r in reads], actor=actor(ctx), session=s)
        return {"key": {"insp_seq": i.insp_seq}, "message": "저장했습니다." + (" " + " ".join(warnings) if warnings else "")}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        i = load_doc(ctx, key, form=FORM, write=True)
        ins.insp_delete(i.insp_seq, actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no}을(를) 지웠습니다."}

    def action_confirm(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM, write=True)
        out = ins.insp_confirm(i.insp_seq, actor=actor(ctx), session=ctx.session)
        return {"message": confirm_message(out), "open": {"program_id": PID, "key": {"insp_seq": i.insp_seq}}, "result": {"ncr_drafts": out["ncr_drafts"]}}

    def action_correct(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM, write=True)
        ins.insp_correct(i.insp_seq, (params or {}).get("reason"), actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no} 정정을 시작했습니다.", "open": {"program_id": PID, "key": {"insp_seq": i.insp_seq}}}

    def action_correct_confirm(self, ctx, key, rows, params) -> dict:
        return self.action_confirm(ctx, key, rows, params)

    def action_report(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM)
        return {"message": "NDE 보고서를 엽니다.", "open_url": report_url(i.insp_seq)}

    def action_ncr(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, form=FORM)
        s = ctx.session
        pick = rows or [{"joint_seq": j.joint_seq, "repair_rev": j.repair_rev, "joint_no": j.joint_no}
                        for j in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq, QiNdeJoint.judge == cd("5514", "불합격", s)))]
        targets = [{"target_kind": "이음", "joint_seq": r["joint_seq"], "target_no": r.get("joint_no"), "defect_rev": r.get("repair_rev"), "qty": 1}
                   for r in pick]
        ncr_ctx = {"channel": "관리화면", "wo_seq": i.wo_seq, "targets": targets, "found_insp_seq": i.insp_seq, "src": "QI", "src_seq": i.insp_seq}
        return {"message": "부적합 발행 창을 엽니다.", "open": {"program_id": "05-10", "key": {"ncr_ctx": ncr_ctx}},
                "result": {"ncr_ctx": ncr_ctx}}

    def jump_to_joints(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "04-11", "cond": {"joint_no": r.get("joint_no")}}

    def jump_to_ncr(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        return {"program_id": "05-10", "cond": {"found_insp_no": h.get("insp_no")}}
