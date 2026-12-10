"""04-13 보수현황 (MES 04 5.21절, 7.11절). 폴더 `[MES] 용접관리`, 종류 조회·처리.

- 시트 한 장: 이음번호, 차수, 보수 상태, 부적합번호, 재작업지시번호·상태(02), 열린 일시, 한도 초과·승인, 보수 WPS·Rev, 결함 제거, 보수 용접, 재검사, 이음 상태.
- [보수 WPS 바꾸기](`actions/change_wps`, `WD.JOINT.EDIT`): 보수 용접이 시작되기 전에만, 유효 개정만(`repair_services.repair_wps_change`).
- [한도 초과 승인]·[반려](`actions/approve_over`·`reject_over`, `WD.REPAIR.OVER`, 사유★).
- [보수 취소](`actions/cancel`, `WD.REPAIR.OVER`, 사유★, 보수 기록이 없을 때만): 05·02가 부르는 `joint_cancel_repair`와 같은 처리.
- Jump [이음현황조회](04-11) `{plant_seq, erp_wo_no, joint_no}`. 04-11의 Jump가 같은 이름(`plant_seq`·`erp_wo_no`·`joint_no`)으로 연다 —
  그래서 조회조건에 `작업지시번호`(원작업지시)를 더했다(12절).
- 데이터 권한: 공장(읽기 공장 403, 처리는 쓰기 공장).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ...wo.models import WoWorkorder
from .. import repair_services as rp
from .. import weld_services as ws
from ..models import WdJoint, WdRepair, WdWps, WdWpsRev
from ._common import need_grade, need_read_plant, need_write_plant, plant_cond, truth
from ._map_common import wo_cond

PID = "04-13"

COLS = [
    F("repair_seq", "보수 키", "int", readonly=True, hidden=True),
    F("joint_no", "이음번호", readonly=True, width=110), F("repair_rev", "차수", "int", readonly=True, width=45),
    F("status_text", "보수 상태", readonly=True, width=90), F("ncr_no", "부적합번호", readonly=True, width=110),
    F("rework_wo_no", "재작업지시번호", readonly=True, width=110), F("rework_status_name", "재작업지시 상태", readonly=True, width=70),
    F("opened_at", "열린 일시", "datetime", readonly=True, width=130), F("over_limit", "한도 초과", "check", readonly=True, width=55),
    F("over_text", "승인", readonly=True, width=70), F("over_approved_at", "승인 일시", "datetime", readonly=True, width=130),
    F("over_reason", "승인 사유", readonly=True, width=140), F("wps_text", "보수 WPS·Rev", readonly=True, width=150),
    F("exc_text", "결함 제거(방법·확인·판정)", readonly=True, width=160), F("exc_checked_name", "확인한 사람", readonly=True, width=70),
    F("exc_at", "제거 확인 일시", "datetime", readonly=True, width=130), F("weld_welders", "보수 용접사", readonly=True, width=90),
    F("weld_done_at", "보수 용접 완료", "datetime", readonly=True, width=130), F("reinsp_text", "재검사(검사번호·결과)", readonly=True, width=160),
    F("joint_status_name", "이음 상태", readonly=True, width=60), F("pwht_reset", "PWHT 다시", "check", readonly=True, width=55),
    F("cancel_reason", "취소 사유", readonly=True, width=140),
]
REASON = [F("reason", "사유", "textarea", required=True)]


@screen(PID)
class RepairStatusScreen(Screen):
    module = "wd"
    name = "보수현황"
    kind = "처리"
    buttons = ["query"]
    actions = [
        Action(id="change_wps", label="보수 WPS 바꾸기", scope="rows", action_cd=ws.FN_JOINT_EDIT, ask="고른 보수 차수의 WPS를 바꾸시겠습니까?",
               params=[F("wps_seq", "WPS", "help", help="wd_wps", required=True), F("rev_no", "Rev(비우면 유효 개정)"),
                       F("combo_no", "조합 번호", "int"), *REASON]),
        Action(id="approve_over", label="한도 초과 승인", scope="rows", action_cd=ws.FN_OVER, ask="고른 보수 차수의 한도 초과를 승인하시겠습니까?",
               params=REASON),
        Action(id="reject_over", label="반려", scope="rows", action_cd=ws.FN_OVER, ask="고른 보수 차수의 한도 초과를 반려하시겠습니까?",
               params=REASON),
        Action(id="cancel", label="보수 취소", scope="rows", action_cd=ws.FN_OVER, ask="고른 보수 차수를 취소하시겠습니까? 보수 기록이 없을 때만 됩니다.",
               params=REASON),
    ]
    jumps = [Jump(id="to_joints", label="이음현황조회", target="04-11", **{"from": "repairs"})]
    cond = [
        plant_cond(),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("ncr_no", "부적합번호"), F("rework_wo_no", "재작업지시번호"),
        F("joint_no", "이음번호"), F("statuses", "보수 상태", "multi", major="4510"), F("over_only", "한도 초과만", "check"),
        F("erp_wo_no", "작업지시번호"),
    ]
    sheets = [Sheet(id="repairs", label="보수", key=["repair_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond["plant_seq"])
        st = cond.get("statuses")
        rows = rp.repair_rows(cond["plant_seq"], session=s, ncr_no=cond.get("ncr_no"), rework_wo_no=cond.get("rework_wo_no"),
                              joint_no=cond.get("joint_no"), statuses=[x for x in str(st).split(",") if x.strip()] if st else None,
                              over_only=truth(cond.get("over_only")), pjt_no=cond.get("pjt_no"), unit_no=cond.get("unit_no"))
        if cond.get("erp_wo_no"):
            wo_seqs = set(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.erp_wo_no.like(f"%{str(cond['erp_wo_no']).strip()}%"))))
            rows = [r for r in rows if r["wo_seq"] in wo_seqs]
        return {"sheets": {"repairs": {"rows": rows}}}

    # ---------------------------------------------------------------- 처리
    def _repairs(self, ctx: ScreenContext, rows) -> list[WdRepair]:
        s = ctx.session
        out = []
        for r in rows or []:
            rep = s.get(WdRepair, int(r["repair_seq"])) if r.get("repair_seq") else None
            if rep is None:
                continue
            need_write_plant(ctx, s.get(WdJoint, rep.joint_seq).plant_seq, "보수 처리")
            out.append(rep)
        if not out:
            raise Invalid("처리할 보수 차수를 시트에서 고르십시오.")
        return out

    def action_change_wps(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        wps = s.get(WdWps, int(params["wps_seq"])) if params.get("wps_seq") else None
        if wps is None:
            raise Invalid("WPS를 고르십시오.")
        rev_no = str(params.get("rev_no") or "").strip()
        rev = (s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == wps.wps_seq, WdWpsRev.rev_no == rev_no)).first() if rev_no
               else (s.get(WdWpsRev, wps.current_rev_seq) if wps.current_rev_seq else None))
        if rev is None:
            raise Invalid("그 WPS의 개정이 없습니다(유효 개정만).")
        need_grade(ctx, rev.sec_grade, "WPS 개정")  # 열람 상한을 넘는 개정은 보수에 걸 수 없다
        reps = self._repairs(ctx, rows)
        for r in reps:
            rp.repair_wps_change(r.repair_seq, rev.wps_rev_seq, params.get("combo_no"), params.get("reason"), ctx.user, session=s)
        return {"message": f"{len(reps)}건의 보수 WPS를 {wps.wps_no} Rev.{rev.rev_no}로 바꿨습니다."}

    def _decide(self, ctx, rows, params, approve: bool) -> dict:
        reps = self._repairs(ctx, rows)
        for r in reps:
            rp.repair_over_decide(r.repair_seq, approve, params.get("reason"), ctx.user, session=ctx.session)
        return {"message": f"{len(reps)}건을 {'승인' if approve else '반려'}했습니다."}

    def action_approve_over(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._decide(ctx, rows, params, True)

    def action_reject_over(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._decide(ctx, rows, params, False)

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        reps = self._repairs(ctx, rows)
        reason = str(params.get("reason") or "").strip()
        if not reason:
            raise Invalid("사유를 넣으십시오.", code="need_reason")
        a = ws.Actor(worker_seq=getattr(ctx.user, "emp_seq", None), user=ctx.user, src="관리화면")
        n = 0
        for r in reps:
            res = rp.joint_cancel_repair_impl(r.repair_seq, reason, by=a, session=ctx.session)
            if not res["ok"]:
                raise Conflict(res["message"], code=res["code"])
            n += res["canceled"]
        return {"message": f"보수 {n}건을 취소했습니다."}

    # ---------------------------------------------------------------- Jump
    def jump_to_joints(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("행을 먼저 고르십시오.")
        r = rows[0]
        rep = ctx.session.get(WdRepair, int(r["repair_seq"])) if r.get("repair_seq") else None
        j = ctx.session.get(WdJoint, rep.joint_seq) if rep else None
        if j is None:
            raise Invalid("고른 행의 이음이 없습니다.")
        return {"cond": wo_cond(ctx, {"wo_seq": j.wo_seq}, joint_no=j.joint_no)}
