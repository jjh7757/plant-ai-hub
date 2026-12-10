"""04-12 용접기록조회 (MES 04 5.20절, 7.15절). 폴더 `[MES] 용접관리`, 종류 조회·처리.

- 탭 [패스]·[취부]·[용접 완료]·[정정 이력](`wd_weld_edit`). 조회조건: 공장★, 용접일(기간), 작업지시번호, 이음번호, 용접사, 프로세스, 실적번호, 재료 LotNo.
- [정정](`actions/edit`, 기능 `WD.WELD.EDIT`): 고른 행(패스·취부·용접 완료 — 행의 키 `pass_seq`·`fitup_seq`·`weld_seq`로 가린다)에 입력 창의 값 중
  넣은 칸만 고친다. 사유★. 고칠 수 없는 칸(이음·차수·용접사·프로세스·실적)은 창에 없다(7.15절). 대조를 다시 해 맞지 않으면 저장하지 않는다.
- [패스 취소](`actions/cancel_pass`, `WD.WELD.EDIT`): 사유★. 검사가 판정된 이음의 패스는 409 `insp_judged`.
- Jump [공정실적조회](03-01): 고른 행의 실적 → `{plant_seq(+_cd·_nm), result_no}`.
- 04-11의 Jump가 `{plant_seq, erp_wo_no, joint_no}`로 연다(조회조건 이름이 같다). 데이터 권한: 공장(읽기 공장 403, 처리는 쓰기 공장). 등급으로 거르지 않는다(8.3절). 반장 예외 권한으로만 읽는 사람(8.1절 `FOREMAN R`)은 자기가 반장인 작업반의 실적에 묶인 기록만 본다.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdWorker
from ...mt.models import MtIdtag
from ...pp.models import PpResult
from ...sy.models import SyPopTerminal, SyUser
from ...sy.services import code_name
from ...wo.models import WoWorkorder
from .. import weld_services as ws
from ..models import WdFitup, WdJoint, WdWeld, WdWeldEdit, WdWeldPass, WdWelder, WdWpsCombo
from ._common import need_read_plant, need_write_plant, plant_cond
from ._map_common import wo_cond

PID = "04-12"

PASS_COLS = [
    F("rec_kind", "구분", readonly=True, width=50, hidden=True),
    F("pass_seq", "패스 키", "int", readonly=True, hidden=True),
    F("start_at", "시작", "datetime", readonly=True, width=130), F("end_at", "끝", "datetime", readonly=True, width=130),
    F("joint_no", "이음번호", readonly=True, width=110), F("repair_rev", "차수", "int", readonly=True, width=45),
    F("pass_no", "패스 번호", "int", readonly=True, width=55), F("layer_kind_name", "층", readonly=True, width=60),
    F("stamp_no", "용접사", readonly=True, width=60), F("welder_name", "성명", readonly=True, width=70),
    F("process_name", "프로세스", readonly=True, width=60), F("wps_text", "WPS·Rev", readonly=True, width=110),
    F("combo_no", "조합", "int", readonly=True, width=45), F("tag_no", "재료 식별표", readonly=True, width=110),
    F("lot_no", "LotNo", readonly=True, width=100), F("filler_dia_mm", "지름", "rate", readonly=True, width=50),
    F("position", "자세", readonly=True, width=45), F("preheat_c", "예열", "int", readonly=True, width=50),
    F("interpass_c", "층간", "int", readonly=True, width=50), F("amp", "전류", "rate", readonly=True, width=55),
    F("volt", "전압", "rate", readonly=True, width=55), F("result_no", "실적번호", readonly=True, width=120),
    F("term_no", "단말", readonly=True, width=90), F("recorded_name", "기록한 사람", readonly=True, width=70),
    F("qual_state_name", "저장 때 자격", readonly=True, width=70), F("qual_expire_at_save", "저장 때 만료일", "date", readonly=True, width=90),
    F("status_name", "상태", readonly=True, width=50), F("note", "메모", readonly=True, width=140),
]
FITUP_COLS = [
    F("rec_kind", "구분", readonly=True, hidden=True), F("fitup_seq", "취부 키", "int", readonly=True, hidden=True),
    F("at", "일시", "datetime", readonly=True, width=130), F("joint_no", "이음번호", readonly=True, width=110),
    F("repair_rev", "차수", "int", readonly=True, width=45), F("gap_mm", "간격", "rate", readonly=True, width=55),
    F("hilo_mm", "단차", "rate", readonly=True, width=55), F("bevel_deg", "각도", "rate", readonly=True, width=55),
    F("clean_ok", "청결", "check", readonly=True, width=45), F("purge_ok", "퍼지", "check", readonly=True, width=45),
    F("tack_stamp", "가용접 용접사", readonly=True, width=80), F("judge_name", "판정", readonly=True, width=55),
    F("is_refit", "재취부", "check", readonly=True, width=50), F("measured_name", "측정한 사람", readonly=True, width=70),
    F("result_no", "실적번호", readonly=True, width=120), F("note", "메모", readonly=True, width=140),
]
WELD_COLS = [
    F("rec_kind", "구분", readonly=True, hidden=True), F("weld_seq", "용접 키", "int", readonly=True, hidden=True),
    F("joint_no", "이음번호", readonly=True, width=110), F("repair_rev", "차수", "int", readonly=True, width=45),
    F("done_at", "완료 일시", "datetime", readonly=True, width=130), F("done_name", "완료한 사람", readonly=True, width=70),
    F("vt_judge_name", "육안 판정", readonly=True, width=60), F("vt_checks", "육안 항목", readonly=True, width=160),
    F("stamp_marked", "스탬프 표시", "check", readonly=True, width=60), F("vt_note", "메모", readonly=True, width=140),
    F("vt_attach_group_seq", "사진", "int", readonly=True, width=50), F("status_name", "상태", readonly=True, width=50),
    F("result_no", "완료 실적", readonly=True, width=120),
]
EDIT_COLS = [
    F("edit_seq", "정정 키", "int", readonly=True, hidden=True), F("at", "일시", "datetime", readonly=True, width=130),
    F("table_text", "대상", readonly=True, width=70), F("target_text", "대상 기록", readonly=True, width=140),
    F("action", "구분", readonly=True, width=45), F("changes_text", "바뀐 칸(이전 → 이후)", readonly=True, width=300),
    F("reason", "사유", readonly=True, width=180), F("by_name", "한 사람", readonly=True, width=80),
]
EDIT_PARAMS = [
    F("reason", "사유", "textarea", required=True),
    F("preheat_c", "예열(°C)", "int"), F("interpass_c", "층간(°C)", "int"), F("amp", "전류(A)", "rate"), F("volt", "전압(V)", "rate"),
    F("cons_issue_seq", "재료 불출 키(같은 분류·같은 용접사)", "int"), F("start_at", "시작", "datetime"), F("end_at", "끝", "datetime"),
    F("note", "메모"), F("gap_mm", "취부 간격(mm)", "rate"), F("hilo_mm", "취부 단차(mm)", "rate"), F("bevel_deg", "취부 각도", "rate"),
    F("judge", "취부 판정", "code", major="6034"), F("vt_judge", "육안 판정", "code", major="6034"), F("vt_note", "육안 메모"),
]
PASS_KEYS = ("preheat_c", "interpass_c", "amp", "volt", "cons_issue_seq", "start_at", "end_at", "note")
FITUP_KEYS = ("gap_mm", "hilo_mm", "bevel_deg", "judge", "note")
WELD_KEYS = ("vt_judge", "vt_note")
TABLE_TEXT = {"wd_weld_pass": "패스", "wd_fitup": "취부", "wd_weld": "용접 완료"}


def _day(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("날짜 형식이 맞지 않습니다.") from None


def _name(s, worker_seq):
    w = s.get(MdWorker, worker_seq) if worker_seq else None
    return w.worker_name if w else None


@screen(PID)
class WeldRecordScreen(Screen):
    module = "wd"
    name = "용접기록조회"
    kind = "처리"
    buttons = ["query"]
    actions = [
        Action(id="edit", label="정정", scope="rows", action_cd=ws.FN_EDIT, ask="고른 기록을 정정하시겠습니까?", params=EDIT_PARAMS),
        Action(id="cancel_pass", label="패스 취소", scope="rows", action_cd=ws.FN_EDIT,
               ask="고른 패스를 취소하시겠습니까? 연속성 기록과 자격을 다시 판정합니다.", params=[F("reason", "사유", "textarea", required=True)]),
    ]
    jumps = [Jump(id="to_result", label="공정실적조회", target="03-01", **{"from": "passes"})]
    cond = [
        plant_cond(),
        F("weld_from", "용접일(부터)", "date"), F("weld_to", "용접일(까지)", "date"),
        F("erp_wo_no", "작업지시번호"), F("joint_no", "이음번호"), F("welder_seq", "용접사", "help", help="welder"),
        F("process", "프로세스", "code", major="4501"), F("result_no", "실적번호"), F("lot_no", "재료 LotNo"),
    ]
    tabs = [Tab(id="t_pass", label="패스", blocks=["passes"]), Tab(id="t_fitup", label="취부", blocks=["fitups"]),
            Tab(id="t_weld", label="용접 완료", blocks=["welds"]), Tab(id="t_edit", label="정정 이력", blocks=["edits"])]
    sheets = [
        Sheet(id="passes", label="패스", key=["pass_seq"], columns=PASS_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="fitups", label="취부", key=["fitup_seq"], columns=FITUP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="welds", label="용접 완료", key=["weld_seq"], columns=WELD_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="edits", label="정정 이력", key=["edit_seq"], columns=EDIT_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------------------------------------------------------------- 조회
    def _foreman_crews(self, ctx: ScreenContext) -> set[int] | None:
        """8.1절 04-12 `FOREMAN R`(반장이 자기 작업반의 기록을 본다): 반장 예외 권한으로만 읽는 사람은 자기가 반장인 작업반의 기록만.
        용접관리·품질책임자·검사원·생산관리·관리자처럼 폴더 권한이 있는 사람은 제한 없음(None)."""
        from ...md.models import MdCrew
        from ...sy import services as _sy

        if _sy.is_super(ctx.user):
            return None
        wseq = _sy.worker_seq_of(ctx.user)
        groups = {g.group_cd for g in _sy.effective_groups(wseq, session=ctx.session)} if wseq is not None else set()
        if "FOREMAN" not in groups or groups & {"SYSADMIN", "PRODCTL", "WELDENG", "INSPECTOR", "QAMGR"}:
            return None
        return set(ctx.session.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == wseq)))

    def _joint_q(self, s, cond: dict):
        q = select(WdJoint.joint_seq).where(WdJoint.plant_seq == cond["plant_seq"])
        if cond.get("joint_no"):
            q = q.where(WdJoint.joint_no.like(f"%{str(cond['joint_no']).strip()}%"))
        return q

    def _wo_seqs(self, s, cond: dict):
        if not cond.get("erp_wo_no"):
            return None
        return list(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.erp_wo_no.like(f"%{str(cond['erp_wo_no']).strip()}%"))))

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond["plant_seq"])
        d0, d1 = _day(cond.get("weld_from")), _day(cond.get("weld_to"))
        jq = self._joint_q(s, cond)
        wos = self._wo_seqs(s, cond)
        result_seq = None
        if cond.get("result_no"):
            result_seq = s.scalar(select(PpResult.result_seq).where(PpResult.result_no == str(cond["result_no"]).strip())) or -1
        joints = {j.joint_seq: j for j in s.scalars(select(WdJoint).where(WdJoint.joint_seq.in_(jq)))}
        crews = self._foreman_crews(ctx)  # None = 제한 없음
        mine = select(PpResult.result_seq).where(PpResult.crew_seq.in_(crews)) if crews is not None else None
        # 패스
        pq = (select(WdWeldPass, WdWeld).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq).where(WdWeld.joint_seq.in_(jq)))
        if wos is not None:
            pq = pq.where(WdWeld.wo_seq.in_(wos))
        if d0:
            pq = pq.where(WdWeldPass.start_at >= datetime.combine(d0, datetime.min.time()))
        if d1:
            pq = pq.where(WdWeldPass.start_at < datetime.combine(d1 + timedelta(days=1), datetime.min.time()))
        if cond.get("welder_seq"):
            pq = pq.where(WdWeldPass.welder_seq == int(cond["welder_seq"]))
        if cond.get("process"):
            pq = pq.where(WdWeldPass.process == cond["process"])
        if result_seq:
            pq = pq.where(WdWeldPass.result_seq == result_seq)
        if cond.get("lot_no"):
            pq = pq.where(WdWeldPass.tag_seq.in_(select(MtIdtag.tag_seq).where(MtIdtag.lot_no.like(f"%{str(cond['lot_no']).strip()}%"))))
        if mine is not None:
            pq = pq.where(WdWeldPass.result_seq.in_(mine))
        passes = []
        for p, w in s.execute(pq.order_by(WdWeldPass.start_at.desc(), WdWeldPass.pass_seq.desc()).limit(3000)):
            j = joints.get(w.joint_seq)
            welder = s.get(WdWelder, p.welder_seq)
            tag = s.get(MtIdtag, p.tag_seq) if p.tag_seq else None
            r = s.get(PpResult, p.result_seq)
            t = s.get(SyPopTerminal, p.term_seq) if p.term_seq else None
            combo = s.get(WdWpsCombo, p.combo_seq) if p.combo_seq else None
            passes.append({"rec_kind": "패스", "pass_seq": p.pass_seq, "weld_seq": w.weld_seq, "start_at": p.start_at, "end_at": p.end_at,
                           "joint_no": j.joint_no if j else None, "repair_rev": w.repair_rev, "pass_no": p.pass_no,
                           "layer_kind_name": code_name(p.layer_kind), "stamp_no": welder.stamp_no if welder else None,
                           "welder_name": _name(s, welder.worker_seq) if welder else None, "process_name": code_name(p.process),
                           "wps_text": ws._wps_label(s, p.wps_rev_seq), "combo_no": combo.combo_no if combo else None,
                           "tag_no": tag.tag_no if tag else None, "lot_no": tag.lot_no if tag else None, "filler_dia_mm": p.filler_dia_mm,
                           "position": p.position, "preheat_c": p.preheat_c, "interpass_c": p.interpass_c, "amp": p.amp, "volt": p.volt,
                           "result_seq": p.result_seq, "result_no": r.result_no if r else None, "term_no": t.term_no if t else None,
                           "recorded_name": _name(s, p.recorded_by), "qual_state_name": code_name(p.qual_state_at_save),
                           "qual_expire_at_save": p.qual_expire_at_save, "status_name": code_name(p.status), "note": p.note,
                           "plant_seq": cond["plant_seq"]})
        # 취부
        fq = select(WdFitup).where(WdFitup.joint_seq.in_(jq))
        if wos is not None:
            fq = fq.where(WdFitup.joint_seq.in_(select(WdJoint.joint_seq).where(WdJoint.wo_seq.in_(wos))))
        if d0:
            fq = fq.where(WdFitup.at >= datetime.combine(d0, datetime.min.time()))
        if d1:
            fq = fq.where(WdFitup.at < datetime.combine(d1 + timedelta(days=1), datetime.min.time()))
        if result_seq:
            fq = fq.where(WdFitup.result_seq == result_seq)
        if mine is not None:
            fq = fq.where(WdFitup.result_seq.in_(mine))
        fitups = []
        for f in s.scalars(fq.order_by(WdFitup.at.desc()).limit(3000)):
            j = joints.get(f.joint_seq)
            tack = s.get(WdWeldPass, f.tack_pass_seq) if f.tack_pass_seq else None
            r = s.get(PpResult, f.result_seq)
            fitups.append({"rec_kind": "취부", "fitup_seq": f.fitup_seq, "at": f.at, "joint_no": j.joint_no if j else None,
                           "repair_rev": f.repair_rev, "gap_mm": f.gap_mm, "hilo_mm": f.hilo_mm, "bevel_deg": f.bevel_deg, "clean_ok": f.clean_ok,
                           "purge_ok": f.purge_ok, "tack_stamp": ws.stamp_of(s, tack.welder_seq) if tack else None,
                           "judge_name": code_name(f.judge), "is_refit": f.is_refit, "measured_name": _name(s, f.measured_by),
                           "result_seq": f.result_seq, "result_no": r.result_no if r else None, "note": f.note, "plant_seq": cond["plant_seq"]})
        # 용접 완료
        wq = select(WdWeld).where(WdWeld.joint_seq.in_(jq), WdWeld.done_at.is_not(None))
        if wos is not None:
            wq = wq.where(WdWeld.wo_seq.in_(wos))
        if d0:
            wq = wq.where(WdWeld.done_at >= datetime.combine(d0, datetime.min.time()))
        if d1:
            wq = wq.where(WdWeld.done_at < datetime.combine(d1 + timedelta(days=1), datetime.min.time()))
        if result_seq:
            wq = wq.where(WdWeld.done_result_seq == result_seq)
        if mine is not None:
            wq = wq.where(WdWeld.done_result_seq.in_(mine))
        welds = []
        for w in s.scalars(wq.order_by(WdWeld.done_at.desc()).limit(3000)):
            j = joints.get(w.joint_seq)
            r = s.get(PpResult, w.done_result_seq) if w.done_result_seq else None
            welds.append({"rec_kind": "완료", "weld_seq": w.weld_seq, "joint_no": j.joint_no if j else None, "repair_rev": w.repair_rev,
                          "done_at": w.done_at, "done_name": _name(s, w.done_by), "vt_judge_name": code_name(w.vt_judge), "vt_checks": w.vt_checks,
                          "stamp_marked": w.stamp_marked, "vt_note": w.vt_note, "vt_attach_group_seq": w.vt_attach_group_seq,
                          "status_name": code_name(w.status), "result_seq": w.done_result_seq, "result_no": r.result_no if r else None,
                          "plant_seq": cond["plant_seq"]})
        # 정정 이력(위 세 탭의 기록에 대한 것)
        targets = {("wd_weld_pass", r["pass_seq"]): f"{r['joint_no']} 패스 {r['pass_no']}" for r in passes}
        targets |= {("wd_fitup", r["fitup_seq"]): f"{r['joint_no']} 취부" for r in fitups}
        targets |= {("wd_weld", r["weld_seq"]): f"{r['joint_no']} R{r['repair_rev']}" for r in welds}
        edits = []
        for e in s.scalars(select(WdWeldEdit).order_by(WdWeldEdit.edit_seq.desc()).limit(5000)):
            t = targets.get((e.table_name, e.row_seq))
            if t is None:
                continue
            try:
                ch = json.loads(e.changes or "[]")
                txt = "; ".join(f"{c.get('item')}: {c.get('before')} → {c.get('after')}" for c in ch)
            except ValueError:
                txt = e.changes
            u = s.get(SyUser, e.by_user) if e.by_user else None
            edits.append({"edit_seq": e.edit_seq, "at": e.at, "table_text": TABLE_TEXT.get(e.table_name, e.table_name), "target_text": t,
                          "action": e.action, "changes_text": txt, "reason": e.reason,
                          "by_name": _name(s, e.by_worker) or (_name(s, u.worker_seq) if u and u.worker_seq else (u.user_id if u else None))})
        return {"sheets": {"passes": {"rows": passes}, "fitups": {"rows": fitups}, "welds": {"rows": welds}, "edits": {"rows": edits}}}

    # ---------------------------------------------------------------- 처리
    def _actor(self, ctx: ScreenContext) -> ws.Actor:
        return ws.Actor(worker_seq=getattr(ctx.user, "emp_seq", None), user=ctx.user, src="관리화면")

    def _plant_of_joint(self, ctx: ScreenContext, joint_seq: int) -> None:
        j = ctx.session.get(WdJoint, joint_seq)
        need_write_plant(ctx, j.plant_seq if j else None, "용접 기록 정정")

    def action_edit(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("정정할 행을 고르십시오.")
        a = self._actor(ctx)
        done = []
        for r in rows:
            if r.get("pass_seq"):
                p = s.get(WdWeldPass, int(r["pass_seq"]))
                if p is None:
                    continue
                self._plant_of_joint(ctx, s.get(WdWeld, p.weld_seq).joint_seq)
                ch = {k: params[k] for k in PASS_KEYS if params.get(k) not in (None, "")}
                done.append(ws.pass_edit(p.pass_seq, ch, params.get("reason"), a, session=s))
            elif r.get("fitup_seq"):
                f = s.get(WdFitup, int(r["fitup_seq"]))
                if f is None:
                    continue
                self._plant_of_joint(ctx, f.joint_seq)
                ch = {k: params[k] for k in FITUP_KEYS if params.get(k) not in (None, "")}
                done.append(ws.fitup_edit(f.fitup_seq, ch, params.get("reason"), a, session=s))
            elif r.get("weld_seq"):
                w = s.get(WdWeld, int(r["weld_seq"]))
                if w is None:
                    continue
                self._plant_of_joint(ctx, w.joint_seq)
                ch = {k: params[k] for k in WELD_KEYS if params.get(k) not in (None, "")}
                done.append(ws.weld_edit(w.weld_seq, ch, params.get("reason"), a, session=s))
        if not done:
            raise Invalid("정정할 행을 고르십시오(패스·취부·용접 완료).")
        return {"message": f"{len(done)}건을 정정했습니다.", "result": {"changes": [d.get("changes") for d in done]}}

    def action_cancel_pass(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        ps = [int(r["pass_seq"]) for r in rows or [] if r.get("pass_seq")]
        if not ps:
            raise Invalid("취소할 패스를 [패스] 탭에서 고르십시오.")
        out = []
        for seq in ps:
            p = s.get(WdWeldPass, seq)
            if p is None:
                continue
            self._plant_of_joint(ctx, s.get(WdWeld, p.weld_seq).joint_seq)
            out.append(ws.pass_cancel_admin(seq, params.get("reason"), self._actor(ctx), session=s))
        return {"message": f"패스 {len(out)}건을 취소했습니다.", "result": {"rows": out}}

    # ---------------------------------------------------------------- Jump
    def jump_to_result(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("행을 먼저 고르십시오.")
        r = rows[0]
        rs = r.get("result_seq")
        if not rs and r.get("pass_seq"):
            p = ctx.session.get(WdWeldPass, int(r["pass_seq"]))
            rs = p.result_seq if p else None
        res = ctx.session.get(PpResult, int(rs)) if rs else None
        if res is None:
            raise Invalid("고른 행의 실적이 없습니다.")
        c = wo_cond(ctx, {"wo_seq": res.wo_seq})
        c.pop("erp_wo_no", None)
        c["result_no"] = res.result_no
        return {"cond": c}
