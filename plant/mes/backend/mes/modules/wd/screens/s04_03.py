"""04-03 WPS적용현황 (MES 04 5.11절, 7.1절).

어느 이음(작업지시)이 어느 WPS 개정을 쓰는지 보고, 용접이 시작되지 않은 이음의 WPS를 같은 WPS의 새 유효 개정으로 바꾼다.

- 조회조건 첫 칸은 `공장`★이다. 공장 데이터 권한(8.3절)은 조회·[개정 바꾸기] 모두 서버가 건다(읽기 공장·쓰기 공장).
- 시트 한 줄 = 이음의 처음 용접(차수 0)이 쓰는 WPS 개정. 열린 보수 차수가 보수 WPS를 가지면 그 차수의 줄이 하나 더 있다.
- [개정 바꾸기]는 `WD.JOINT.EDIT`(용접관리). 용접이 시작된 이음은 바꾸지 않고(그 용접은 그 개정으로 한 것), 새 개정의 조합과 다시 대조해
  맞지 않는 이음은 건너뛰고 목록을 보인다(`wd/wps_services.py` `joint_wps_change`).
- 바꾼 것은 이음 이력(`정정`)과 01 데이터 변경 기록에 남는다.
"""

from __future__ import annotations

from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...md.models import MdPlant
from .. import wps_services as ws
from ..models import WdJoint
from ._common import need_read_plant, need_write_plant, plant_cond, truth

PID = "04-03"

USAGE_COLS = [
    F("joint_seq", "이음", "int", hidden=True),
    F("repair_seq", "보수", "int", hidden=True),
    F("wps_seq", "WPS", "int", hidden=True),
    F("wps_rev_seq", "개정", "int", hidden=True),
    F("wps_no", "WPS 번호", readonly=True, width=120),
    F("rev_no", "Rev", readonly=True, width=50),
    F("rev_status", "개정 상태", "code", major="1510", readonly=True, width=80),
    F("joint_no", "이음번호", readonly=True, width=120),
    F("status", "이음 상태", "code", major="4504", readonly=True, width=80),
    F("repair_rev", "차수", "int", readonly=True, width=50),
    F("item_seq", "품목", "help", help="item", readonly=True, width=160),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("combo_no", "조합 번호", "int", readonly=True, width=80),
    F("started", "용접 시작 여부", "check", readonly=True, width=90),
]


@screen(PID)
class WpsUsageScreen(Screen):
    module = "wd"
    name = "WPS적용현황"
    kind = "처리"
    actions = [
        Action(id="change_rev", label="개정 바꾸기", scope="rows", need="rw", action_cd=ws.FN_JOINT_EDIT,
               ask="고른 이음의 WPS를 새 개정으로 바꾸시겠습니까? 용접이 시작된 이음과 새 개정의 조합에 맞지 않는 이음은 건너뜁니다.",
               params=[F("new_rev_no", "새 Rev", required=True), F("reason", "사유", required=True)]),
    ]
    jumps = [Jump(id="to_weldmap", label="이음일람표", target="04-10", **{"from": "usage"})]
    cond = [
        plant_cond(),
        F("wps_no", "WPS 번호"),
        F("rev_no", "Rev"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("erp_wo_no", "작업지시번호"),
        F("joint_status", "이음 상태", "code", major="4504"),
        F("not_effective", "유효가 아닌 개정을 쓰는 이음만", "check"),
    ]
    sheets = [Sheet(id="usage", label="WPS 적용 현황", key=["joint_seq", "repair_rev"], columns=USAGE_COLS, editable=False, row_add=False,
                    row_delete=False)]

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond["plant_seq"])
        rows = ws.wps_usage(cond["plant_seq"], wps_no=cond.get("wps_no"), rev_no=cond.get("rev_no"), pjt_no=cond.get("pjt_no"),
                            unit_no=cond.get("unit_no"), erp_wo_no=cond.get("erp_wo_no"), joint_status=cond.get("joint_status"),
                            not_effective_only=truth(cond.get("not_effective")), session=s)
        fill_help(s, rows, "item_seq", "item")
        return {"sheets": {"usage": {"rows": rows}}}

    # ---------------------------------------------------------------- 처리 버튼
    def action_change_rev(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        seen: set[tuple[int, int]] = set()
        targets: list[tuple[int, int]] = []
        for r in rows:  # 요청의 행은 이음·차수 키로만 쓴다(나머지는 서버가 다시 읽는다)
            if not r.get("joint_seq"):
                continue
            k = (int(r["joint_seq"]), int(r.get("repair_rev") or 0))
            if k not in seen:
                seen.add(k)
                targets.append(k)
        if not targets:
            raise Invalid("바꿀 이음을 먼저 고르십시오.")
        for joint_seq, _ in targets:
            j = s.get(WdJoint, joint_seq)
            if j is None:
                raise Invalid("없는 이음이 섞여 있습니다. 다시 조회하십시오.")
            need_read_plant(ctx, j.plant_seq)
            need_write_plant(ctx, j.plant_seq, "WPS 개정 바꾸기")
        changed, skipped = [], []
        for joint_seq, repair_rev in targets:
            r = ws.joint_wps_change(joint_seq, repair_rev, params["new_rev_no"], params["reason"], ctx.user, session=s)
            (changed if r["ok"] else skipped).append(r)
        msg = f"{len(changed)}건 바꿨습니다."
        if skipped:
            msg += f" {len(skipped)}건은 건너뛰었습니다: " + " / ".join(f"{x['joint_no']}({x['reason']})" for x in skipped[:5])
            if len(skipped) > 5:
                msg += f" 외 {len(skipped) - 5}건"
        return {"message": msg, "result": {"changed": changed, "skipped": skipped}}

    # ---------------------------------------------------------------- Jump
    def jump_to_weldmap(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        j = ctx.session.get(WdJoint, int(r["joint_seq"])) if r.get("joint_seq") else None
        cond: dict = {}
        if j is not None:
            need_read_plant(ctx, j.plant_seq)  # 읽기 범위 밖 공장의 이음이면 작업지시번호·공장을 돌려주지 않는다
            p = ctx.session.get(MdPlant, j.plant_seq)
            cond = {"plant_seq": j.plant_seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name, "erp_wo_no": r.get("erp_wo_no")}
        return {"cond": cond}
