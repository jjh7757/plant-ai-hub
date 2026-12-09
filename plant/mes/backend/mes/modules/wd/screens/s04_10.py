"""04-10 이음일람표 (MES 04 5.18절, 7.8절, 6.5절).

작업지시(용접 공정) 하나에 이음 일람표(weld map) 하나를 등록하고 확정한다. 이음번호는 저장 때 채번한다(품목 약호-이음유형 약호-3자리).

- 왼쪽 시트 = 작업지시별 일람표 목록(조회조건에 맞는 것. ☐일람표 없는 용접 작업지시를 켜면 배분·진행 상태에서 아직 일람표가 없는 작업지시),
  오른쪽 = 머리(작업지시·품목·도면) + 탭 [이음]·[검사 요구]·[이력]. 설계서가 목록 배치를 적지 않아 여러 일람표 중에서 고르도록 왼쪽 목록으로 만들었다
  (04-01과 같은 모양). 일람표가 없는 작업지시를 고르면 머리가 채워진 새 일람표가 열린다(저장하면 만든다). [신규]에서는 작업지시번호를 직접 넣는다.
- Jump 04-03 [이음일람표]가 `{plant_seq, erp_wo_no}`로 이 화면을 연다(조회조건 이름을 받는다).
- 규칙(7.8절)은 `wd/weldmap_services.py`가 지킨다. 화면은 데이터 권한(공장)과 기능 권한(`WD.JOINT.EDIT`·`WD.WELDMAP.CONFIRM`)만 건다.
- 저장: 머리(도면번호·Rev·비고) + 이음 시트(A·U·D) + 검사 요구 시트(U·D). 새 검사 요구는 [검사 요구 추가](고른 이음 모두)로 넣는다(새 행은 어느 이음 것인지 알 수 없어서).
- 이음 시트의 마지막 열 `확정 전 확인`은 확정을 막는 것(조합 없음·P번호 없음·WPS 대조 실패·검사 요구 없음)을 미리 보인다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...md.models import MdItem, MdProc
from ...wo.models import WoWorkorder
from ...wo.services import weld_proc_cds
from ...sy.services import code
from .. import weldmap_services as wm
from ..models import WdJoint, WdJointHist, WdJointNde, WdWeldmap, WdWpsCombo, WdWpsRev
from ._common import need_read_plant, need_write_plant, plant_cond, require_func, truth, user_labels
from ._map_common import HIST_COLS, JOINT_COLS, NDE_COLS, wo_cond

PID = "04-10"

LIST_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("map_seq", "일람표", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=120),
    F("item_name", "품명", readonly=True, width=170),
    F("pjt_no", "프로젝트", readonly=True, width=100),
    F("unit_no", "호기", readonly=True, width=70),
    F("status", "상태", "code", major="4520", readonly=True, width=60),
    F("joint_cnt", "이음 수", "int", readonly=True, width=60),
]

HEAD = [
    F("map_seq", "일람표", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("attach_group_seq", "weld map 그림", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", required=True, key_edit=True, width=3),
    F("item_seq", "품목", "help", help="item", readonly=True, width=3),
    F("item_abbr", "품목 약호", readonly=True, width=2),
    F("pjt_no", "프로젝트", readonly=True, width=2),
    F("unit_no", "호기", readonly=True, width=2),
    F("drawing_no", "도면번호", required=True, width=3),
    F("dwg_rev_no", "도면 Rev", width=1),
    F("joint_cnt", "이음 수", "int", readonly=True, width=1),
    F("status", "상태", "code", major="4520", readonly=True, width=1),
    F("confirmed_by_nm", "확정한 사람", readonly=True, width=2),
    F("confirmed_at", "확정일", "datetime", readonly=True, width=2),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=1),
    F("remark", "비고", width=4),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]

RANGE_PARAMS = [
    F("jt_seq", "이음유형", "help", help="wd_joint_type", required=True),
    F("count", "개수", "int", required=True),
    F("start_loc", "시작 위치(예 A-01)"),
    F("sheet_no", "도면 시트"),
    F("weld_position", "자세", required=True),
    F("od_mm", "외경(mm)", "rate"),
    F("thk_mm", "두께(mm)", "rate", required=True),
    F("wps_seq", "WPS", "help", help="wd_wps", required=True),
    F("rev_no", "WPS Rev(비우면 유효 개정)"),
]


@screen(PID)
class WeldmapScreen(Screen):
    module = "wd"
    name = "이음일람표"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    actions = [
        Action(id="add_range", label="범위 추가", scope="doc", need="rw", action_cd=wm.FN_EDIT, params=RANGE_PARAMS),
        Action(id="add_nde", label="검사 요구 추가", scope="rows", need="rw", action_cd=wm.FN_EDIT,
               ask="고른 이음마다 이 검사 요구를 더하시겠습니까?",
               params=[F("insp_item_seq", "방법", "help", help="wd_insp_item", required=True), F("extent_pct", "범위(%)", "rate", required=True),
                       F("stage", "시점", "code", major="4508", required=True)]),
        Action(id="confirm", label="확정", scope="doc", need="rw", action_cd=wm.FN_CONFIRM, ask="이 일람표를 확정하시겠습니까? 확정하면 POP에 보입니다."),
        Action(id="cancel_confirm", label="확정 취소", scope="doc", need="rw", action_cd=wm.FN_CONFIRM,
               ask="확정을 취소하시겠습니까? 기록이 있는 이음이 있으면 할 수 없습니다.", params=[F("reason", "사유")]),
        Action(id="void", label="무효", scope="rows", need="rw", action_cd=wm.FN_EDIT, ask="고른 이음을 무효로 하시겠습니까?",
               params=[F("reason", "무효 사유", required=True)]),
    ]
    jumps = [
        Jump(id="to_status", label="이음현황조회", target="04-11", **{"from": "head"}),
        Jump(id="to_wps", label="WPS적용현황", target="04-03", **{"from": "head"}),
        Jump(id="to_print", label="출력", target="04-18", **{"from": "head"}),
        Jump(id="to_label", label="꼬리표 출력", target="04-18", **{"from": "head"}),
    ]
    cond = [
        plant_cond(),
        F("erp_wo_no", "작업지시번호"),
        F("item_seq", "품목", "help", help="item"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("map_status", "일람표 상태", "code", major="4520"),
        F("no_map", "일람표 없는 용접 작업지시", "check"),
    ]
    layout = Layout(left=["list"], left_width=470)
    head = Head(key=["map_seq"], fields=HEAD)
    tabs = [
        Tab(id="t_joints", label="이음", blocks=["joints"]),
        Tab(id="t_nde", label="검사 요구", blocks=["nde"]),
        Tab(id="t_hist", label="이력", blocks=["hist"]),
    ]
    sheets = [
        Sheet(id="list", label="일람표", key=["wo_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="joints", label="이음", key=["joint_seq"], columns=JOINT_COLS, select_query=True),
        Sheet(id="nde", label="검사 요구", key=["nde_seq"], columns=NDE_COLS, row_add=False),
        Sheet(id="hist", label="이력", key=["at", "joint_no", "event"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("wd_weldmap", "map_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            if ctx.query_from == "joints" and key.get("joint_seq"):
                return self._joint_detail(ctx, int(key["joint_seq"]))
            return self._one(ctx, key)
        need_read_plant(ctx, cond.get("plant_seq"))
        return {"sheets": {"list": {"rows": self._list(ctx, cond)}}}

    def _list(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        procs = select(MdProc.proc_seq).where(MdProc.proc_cd.in_(weld_proc_cds(session=s) or {"-"}))
        q = (select(WoWorkorder, WdWeldmap).outerjoin(WdWeldmap, WdWeldmap.wo_seq == WoWorkorder.wo_seq)
             .where(WoWorkorder.plant_seq == cond["plant_seq"], WoWorkorder.proc_seq.in_(procs), WoWorkorder.orig_wo_seq.is_(None)))
        if truth(cond.get("no_map")):
            q = q.where(WdWeldmap.map_seq.is_(None), WoWorkorder.status.in_([code("2501", "배분", session=s), code("2501", "진행", session=s)]))
        else:
            q = q.where(WdWeldmap.map_seq.is_not(None))
            if cond.get("map_status"):
                q = q.where(WdWeldmap.status == cond["map_status"])
        if cond.get("erp_wo_no"):
            q = q.where(WoWorkorder.erp_wo_no.contains(cond["erp_wo_no"].strip()))
        if cond.get("item_seq"):
            q = q.where(WoWorkorder.item_seq == cond["item_seq"])
        if cond.get("pjt_no"):
            q = q.where(WoWorkorder.pjt_no.contains(cond["pjt_no"].strip()))
        if cond.get("unit_no"):
            q = q.where(WoWorkorder.unit_no.contains(cond["unit_no"].strip()))
        rows = []
        for w, m in s.execute(q.order_by(WoWorkorder.erp_wo_no).limit(2000)):
            it = s.get(MdItem, w.item_seq)
            rows.append({"wo_seq": w.wo_seq, "map_seq": m.map_seq if m else None, "erp_wo_no": w.erp_wo_no, "item_name": it.item_name if it else None,
                         "pjt_no": w.pjt_no, "unit_no": w.unit_no, "status": m.status if m else None, "joint_cnt": m.joint_cnt if m else 0})
        return rows

    def _one(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        mp = None
        if key.get("map_seq"):
            mp = s.get(WdWeldmap, int(key["map_seq"]))
            if mp is None:
                raise NotFound("일람표가 없습니다. 다시 조회하십시오.")
        elif key.get("wo_seq"):
            mp = wm.weldmap_get(wo_seq=int(key["wo_seq"]), session=s)
        if mp is None:  # 일람표가 없는 작업지시: 머리만 채운 새 일람표
            w = wm.weld_wo_of(int(key["wo_seq"]) if key.get("wo_seq") else (key.get("erp_wo_no") or ""), session=s)
            need_read_plant(ctx, w.plant_seq)
            return {"head": self._new_head(ctx, w), "sheets": {"joints": {"rows": []}, "nde": {"rows": []}, "hist": {"rows": []}}}
        need_read_plant(ctx, mp.plant_seq)
        return {"head": self._head(ctx, mp), "sheets": {"joints": {"rows": self._joint_rows(ctx, mp)}, "nde": {"rows": []}, "hist": {"rows": self._hist_rows(ctx, mp)}}}

    def _new_head(self, ctx: ScreenContext, w: WoWorkorder) -> dict:
        s = ctx.session
        it = s.get(MdItem, w.item_seq)
        dwg = wm.default_drawing(s, w)
        from ...md.models import MdDrawing, MdDrawingRev

        rev = None
        if dwg:
            d = s.scalars(select(MdDrawing).where(MdDrawing.drawing_no == dwg)).first()
            r = s.get(MdDrawingRev, d.current_rev_seq) if d is not None and d.current_rev_seq else None
            rev = r.rev_no if r else None
        head = {"map_seq": None, "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "attach_group_seq": None, "erp_wo_no": w.erp_wo_no,
                "item_seq": w.item_seq, "item_abbr": it.item_abbr if it else None, "pjt_no": w.pjt_no, "unit_no": w.unit_no, "drawing_no": dwg,
                "dwg_rev_no": rev, "joint_cnt": 0, "status": None, "confirmed_by_nm": None, "confirmed_at": None, "sec_grade": w.sec_grade,
                "remark": None, "updated_at": None}
        fill_help(s, [head], "item_seq", "item")
        return head

    def _head(self, ctx: ScreenContext, mp: WdWeldmap) -> dict:
        s = ctx.session
        w = s.get(WoWorkorder, mp.wo_seq)
        it = s.get(MdItem, mp.item_seq)
        who = user_labels(s, {mp.confirmed_by})
        head = {"map_seq": mp.map_seq, "wo_seq": mp.wo_seq, "plant_seq": mp.plant_seq, "attach_group_seq": mp.map_attach_group_seq,
                "erp_wo_no": w.erp_wo_no if w else None, "item_seq": mp.item_seq, "item_abbr": it.item_abbr if it else None, "pjt_no": mp.pjt_no,
                "unit_no": mp.unit_no, "drawing_no": mp.drawing_no, "dwg_rev_no": mp.dwg_rev_no, "joint_cnt": mp.joint_cnt, "status": mp.status,
                "confirmed_by_nm": who.get(mp.confirmed_by), "confirmed_at": mp.confirmed_at, "sec_grade": mp.sec_grade, "remark": mp.remark,
                "updated_at": mp.updated_at}
        fill_help(s, [head], "item_seq", "item")
        return head

    def _joint_rows(self, ctx: ScreenContext, mp: WdWeldmap) -> list[dict]:
        s = ctx.session
        joints = wm.map_joints(s, mp.map_seq)
        iss: dict[int, list[str]] = {}
        for it in wm.weldmap_issues(mp.map_seq, session=s)["joints"]:
            iss.setdefault(it["row"], []).append(it["message"].split(": ", 1)[-1])
        revs = {r.wps_rev_seq: r for r in s.scalars(select(WdWpsRev).where(WdWpsRev.wps_rev_seq.in_({j.wps_rev_seq for j in joints})))} if joints else {}
        combos = {c.combo_seq: c.combo_no for c in s.scalars(select(WdWpsCombo).where(WdWpsCombo.combo_seq.in_({j.combo_seq for j in joints if j.combo_seq})))} if joints else {}
        rows = []
        for i, j in enumerate(joints):
            rev = revs.get(j.wps_rev_seq)
            rows.append({
                "joint_seq": j.joint_seq, "wps_rev_seq": j.wps_rev_seq, "combo_seq": j.combo_seq, "base_a_seq": j.base_a_seq, "base_b_seq": j.base_b_seq,
                "joint_no": j.joint_no, "jt_seq": j.jt_seq, "sheet_no": j.sheet_no, "location": j.location, "weld_position": j.weld_position,
                "od_mm": j.od_mm, "thk_mm": j.thk_mm, "base_a_kind": j.base_a_kind, "base_a_no": j.base_a_no, "base_b_kind": j.base_b_kind,
                "base_b_no": j.base_b_no, "base_a_p_no": j.base_a_p_no, "base_b_p_no": j.base_b_p_no, "base_a_heat": j.base_a_heat,
                "base_b_heat": j.base_b_heat, "wps_seq": rev.wps_seq if rev else None, "rev_no": rev.rev_no if rev else None,
                "combo_no": combos.get(j.combo_seq), "pwht_req": j.pwht_req, "status": j.status, "is_void": j.is_void, "void_reason": j.void_reason,
                "remark": j.remark, "issue_text": " / ".join(iss.get(i, [])) or None})
        fill_help(s, rows, "jt_seq", "wd_joint_type")
        fill_help(s, rows, "wps_seq", "wd_wps")
        return rows

    def _joint_detail(self, ctx: ScreenContext, joint_seq: int) -> dict:
        """이음 하나를 고르면: 그 이음의 검사 요구와 이력만."""
        s = ctx.session
        j = s.get(WdJoint, joint_seq)
        if j is None:
            raise NotFound("이음이 없습니다. 다시 조회하십시오.")
        need_read_plant(ctx, j.plant_seq)
        nde = [{"nde_seq": n.nde_seq, "joint_seq": n.joint_seq, "joint_no": j.joint_no, "repair_rev": n.repair_rev, "insp_item_seq": n.insp_item_seq,
                "extent_pct": n.extent_pct, "stage": n.stage, "req_status": n.req_status, "insp_no": n.insp_no, "src_note": n.src_note}
               for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == joint_seq).order_by(WdJointNde.repair_rev, WdJointNde.nde_seq))]
        fill_help(s, nde, "insp_item_seq", "wd_insp_item")
        return {"sheets": {"nde": {"rows": nde}, "hist": {"rows": self._hist(ctx, [j])}}}

    def _hist_rows(self, ctx: ScreenContext, mp: WdWeldmap) -> list[dict]:
        return self._hist(ctx, wm.map_joints(ctx.session, mp.map_seq))

    def _hist(self, ctx: ScreenContext, joints: list[WdJoint]) -> list[dict]:
        s = ctx.session
        if not joints:
            return []
        nos = {j.joint_seq: j.joint_no for j in joints}
        hs = list(s.scalars(select(WdJointHist).where(WdJointHist.joint_seq.in_(list(nos))).order_by(WdJointHist.hist_seq.desc()).limit(500)))
        who = user_labels(s, {h.by_user for h in hs})
        return [{"at": h.at, "joint_no": nos[h.joint_seq], "event": h.event, "from_status": h.from_status, "to_status": h.to_status,
                 "repair_rev": h.repair_rev, "ref_text": h.ref_text, "src": h.src, "by_user_nm": who.get(h.by_user), "detail": h.detail} for h in hs]

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        require_func(ctx, wm.FN_EDIT, "일람표 저장")
        head = head or {}
        if not head.get("map_seq"):
            w = wm.weld_wo_of(int(head["wo_seq"]) if head.get("wo_seq") else head.get("erp_wo_no"), session=s)
            need_write_plant(ctx, w.plant_seq, "일람표 저장")
            mp = wm.weldmap_create(w, ctx.user, drawing_no=head.get("drawing_no"), dwg_rev_no=head.get("dwg_rev_no"), remark=head.get("remark"), session=s)
        else:
            mp = s.get(WdWeldmap, int(head["map_seq"]))
            if mp is None:
                raise NotFound("일람표가 없습니다. 다시 조회하십시오.")
            need_write_plant(ctx, mp.plant_seq, "일람표 저장")
            check_updated_at(mp, head.get("updated_at"))
            wm.weldmap_update_head(mp, ctx.user, drawing_no=head.get("drawing_no"), dwg_rev_no=head.get("dwg_rev_no"), remark=head.get("remark"), session=s)
        res = wm.joints_save(mp.map_seq, sheets.get("joints") or [], ctx.user, session=s)
        nd = wm.nde_save(mp.map_seq, sheets.get("nde") or [], ctx.user, session=s)
        msg = f"저장했습니다. 이음 추가 {len(res['added'])}·수정 {len(res['updated'])}·삭제 {len(res['deleted'])}개"
        if nd["added"] or nd["updated"] or nd["deleted"]:
            msg += f", 검사 요구 {nd['added'] + nd['updated'] + nd['deleted']}건"
        if res["warnings"]:
            msg += f". 확인: {res['warnings'][0]}" + (f" 외 {len(res['warnings']) - 1}건" if len(res["warnings"]) > 1 else "")
        s.flush()
        return {"key": {"map_seq": mp.map_seq, "wo_seq": mp.wo_seq}, "message": msg}

    # ---------------------------------------------------------------- 처리 버튼
    def _target(self, ctx: ScreenContext, key: dict | None, *, write: bool = True) -> WdWeldmap:
        s = ctx.session
        if not key or not key.get("map_seq"):
            raise Invalid("일람표를 먼저 저장하거나 여십시오.")
        mp = s.get(WdWeldmap, int(key["map_seq"]))
        if mp is None:
            raise NotFound("일람표가 없습니다. 다시 조회하십시오.")
        need_read_plant(ctx, mp.plant_seq)
        if write:
            need_write_plant(ctx, mp.plant_seq, "일람표 처리")
        return mp

    @staticmethod
    def _open(mp: WdWeldmap, message: str, **extra) -> dict:
        return {"message": message, "open": {"program_id": PID, "key": {"map_seq": mp.map_seq, "wo_seq": mp.wo_seq}}, **extra}

    def action_confirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        mp = self._target(ctx, key)
        wm.weldmap_confirm(mp.map_seq, ctx.user, session=ctx.session)
        return self._open(mp, f"확정했습니다. 이음 {mp.joint_cnt}개가 POP에 보입니다.")

    def action_cancel_confirm(self, ctx: ScreenContext, key, rows, params) -> dict:
        mp = self._target(ctx, key)
        wm.weldmap_confirm_cancel(mp.map_seq, ctx.user, params.get("reason"), session=ctx.session)
        return self._open(mp, "확정을 취소했습니다.")

    def action_void(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        seqs = [int(r["joint_seq"]) for r in rows if r.get("joint_seq")]
        if not seqs:
            raise Invalid("무효로 할 이음을 먼저 고르십시오(저장한 이음만).")
        joints = [s.get(WdJoint, x) for x in seqs]
        if any(j is None for j in joints):
            raise Invalid("없는 이음이 섞여 있습니다. 다시 조회하십시오.")
        for j in joints:
            need_read_plant(ctx, j.plant_seq)
            need_write_plant(ctx, j.plant_seq, "이음 무효 처리")
        for j in joints:
            wm.joint_void(j.joint_seq, params["reason"], ctx.user, session=s)
        mp = s.get(WdWeldmap, joints[0].map_seq)
        return self._open(mp, f"{len(joints)}개 이음을 무효로 했습니다.")

    def action_add_range(self, ctx: ScreenContext, key, rows, params) -> dict:
        mp = self._target(ctx, key)
        template = {k: params.get(k) for k in ("sheet_no", "weld_position", "od_mm", "thk_mm", "wps_seq", "rev_no")}
        r = wm.joints_add_range(mp.map_seq, params["jt_seq"], params["count"], template, ctx.user, start_loc=params.get("start_loc"), session=ctx.session)
        first, last = r["added"][0]["joint_no"], r["added"][-1]["joint_no"]
        msg = f"이음 {len(r['added'])}개를 만들었습니다({first}~{last})."
        if r["warnings"]:
            msg += f" 확인: {r['warnings'][0]}"
        return self._open(mp, msg)

    def action_add_nde(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        seqs = [int(r["joint_seq"]) for r in rows if r.get("joint_seq")]
        if not seqs:
            raise Invalid("검사 요구를 더할 이음을 먼저 고르십시오(저장한 이음만).")
        j0 = s.get(WdJoint, seqs[0])
        if j0 is None:
            raise Invalid("없는 이음입니다. 다시 조회하십시오.")
        mp = s.get(WdWeldmap, j0.map_seq)
        need_read_plant(ctx, mp.plant_seq)
        need_write_plant(ctx, mp.plant_seq, "검사 요구 추가")
        wm.nde_save(mp.map_seq, [{"_state": "A", "joint_seq": x, "insp_item_seq": params["insp_item_seq"], "extent_pct": params["extent_pct"],
                                  "stage": params["stage"]} for x in seqs], ctx.user, session=s)
        return self._open(mp, f"이음 {len(seqs)}개에 검사 요구를 더했습니다.")

    # ---------------------------------------------------------------- Jump
    def _head_row(self, rows: list[dict]) -> dict:
        if not rows or not (rows[0].get("erp_wo_no") or rows[0].get("wo_seq")):
            raise Invalid("일람표를 먼저 여십시오.")
        return rows[0]

    def jump_to_status(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"cond": wo_cond(ctx, self._head_row(rows))}

    def jump_to_wps(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"cond": wo_cond(ctx, self._head_row(rows))}

    def jump_to_print(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"cond": wo_cond(ctx, self._head_row(rows), print_kind="일람표")}

    def jump_to_label(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"cond": wo_cond(ctx, self._head_row(rows), print_kind="꼬리표")}
