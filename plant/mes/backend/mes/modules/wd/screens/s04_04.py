"""04-04 용접사등록 (MES 04 5.12절, 6.3절, 7.3·7.6절).

01 작업자에 스탬프를 붙여 용접사로 등록하고, 자격(WPQ)·프로세스별 상태·자격 이력을 다룬다.

- 왼쪽 시트 = 용접사 목록(공용 틀의 왼쪽 목록 배치, 04-01과 같은 모양), 오른쪽 = 머리(용접사) + 탭 [자격(WPQ)]·[프로세스별 상태]·[자격 이력].
- [WPQ 추가]는 [자격(WPQ)] 시트에 새 행을 붙이는 버튼이고 저장이 등록이다(결과 `합격`이면 유효 WPQ + 연속성 `자격시험` 줄 + 상태 다시 판정, 7.6절).
- 파일(WPQ 양식·시험 성적)은 공용 첨부 탭이다. 화면 틀의 첨부 탭이 머리 하나에 묶음 하나라서 **용접사마다 묶음 하나**를 그 용접사의 WPQ들이
  함께 쓴다(12절). WPQ를 저장하려면 그 묶음에 파일이 있어야 한다(★).
- 기능 권한: 저장·[정지]·[사용]·[자격 다시 판정]·[WPQ 추가]는 `WD.WELDER.EDIT`(용접관리), [자격 취소]·[취소 해제]는 `WD.QUAL.CANCEL`(품질책임자).
- 데이터 권한: 그 작업자의 공장이 읽기 공장일 때만 보이고, 저장은 쓰기 공장일 때만 한다(8.3절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...md.models import MdPlant, MdWorker
from ...md.screens._common import need_write_plant
from ...md.screens._doc_common import user_labels
from ...sy import attach_services as att
from ...sy.services import code, code_name
from .. import qual_services as qs
from ..models import WdQualHist, WdQualState, WdWelder, WdWpq
from ._common import DEFAULT_GRADE, MM, need_grade, over_ceiling, plant_cond, require_func
from ._qual_common import need_welder_plant, state_line, welder_scope, worker_cols

PID = "04-04"

HEAD = [
    F("welder_seq", "용접사", "int", hidden=True),
    F("attach_group_seq", "WPQ 파일", "int", hidden=True),
    F("worker_seq", "작업자", "help", help="worker", required=True, key_edit=True),
    F("emp_no", "사번", readonly=True),
    F("worker_name", "성명", readonly=True),
    F("stamp_no", "스탬프", required=True),
    F("emp_kind_nm", "고용형태", readonly=True),
    F("dept_cd", "부서", readonly=True),
    F("cust_name", "소속업체", readonly=True),
    F("work_status_nm", "재직", readonly=True),
    F("contract_from", "계약 시작", "date", readonly=True),
    F("contract_to", "계약 종료", "date", readonly=True),
    F("registered_at", "등록일", "date", readonly=True),
    F("stamp_assigned_by_nm", "스탬프 지정한 사람", readonly=True),
    F("status", "용접사 상태", "code", major="4517", readonly=True),
    F("remark", "비고", width=3),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
LIST_COLS = [
    F("welder_seq", "용접사", "int", hidden=True),
    F("stamp_no", "스탬프", readonly=True, width=70),
    F("worker_name", "성명", readonly=True, width=80),
    F("emp_no", "사번", readonly=True, width=90),
    F("cust_name", "소속업체", readonly=True, width=110),
    F("status", "상태", "code", major="4517", readonly=True, width=60),
    F("qual_text", "자격", readonly=True, width=170),
]
WPQ_COLS = [
    F("wpq_seq", "WPQ", "int", hidden=True),
    F("wpq_no", "WPQ 번호", required=True, key_edit=True, width=130),
    F("process", "프로세스", "code", major="4501", required=True, key_edit=True, width=80),
    F("test_kind", "시험구분", "code", major="4518", required=True, key_edit=True, width=80),
    F("test_date", "시험일", "date", required=True, key_edit=True, width=95),
    F("test_wps_rev_seq", "시험 WPS Rev", "int", width=90),
    F("cp_p_no", "시험편 P번호", width=80),
    F("cp_thk_mm", "시험편 두께", MM, required=True, width=80),
    F("cp_od_mm", "시험편 외경", MM, width=80),
    F("cp_position", "시험편 자세", width=80),
    F("cp_f_no", "시험편 F번호", width=80),
    F("cp_backing", "시험편 백킹", width=80),
    F("test_method", "시험 방법", width=100),
    F("result", "결과", "code", major="6034", required=True, key_edit=True, width=70),
    F("witness", "감독자", required=True, width=90),
    F("test_org", "시험 기관", width=100),
    F("rng_thk_max_mm", "두께 상한", MM, width=80),
    F("rng_od_min_mm", "외경 하한", MM, width=80),
    F("rng_positions", "자세 범위", width=110),
    F("rng_f_nos", "F번호 범위", width=80),
    F("rng_backing", "백킹 범위", width=90),
    F("rng_p_nos", "모재 P번호 범위", width=110),
    F("sec_grade", "등급", "code", major="1511", default=DEFAULT_GRADE, width=70),
    F("status", "상태", "code", major="4519", readonly=True, width=60),
    F("canceled_by_nm", "취소한 사람", readonly=True, width=80),
    F("canceled_at", "취소일", "datetime", readonly=True, width=120),
    F("cancel_reason", "취소 사유", readonly=True, width=160),
    F("cancel_released_by_nm", "취소 해제한 사람", readonly=True, width=90),
    F("cancel_released_at", "취소 해제일", "datetime", readonly=True, width=120),
    F("cancel_release_reason", "취소 해제 사유", readonly=True, width=160),
    F("file_count", "파일 수", "int", readonly=True, width=60),
]
STATE_COLS = [
    F("process", "프로세스", "code", major="4501", readonly=True, width=80),
    F("qual_state", "상태", "code", major="4503", readonly=True, width=80),
    F("last_used_date", "마지막 사용일", "date", readonly=True, width=100),
    F("last_used_src", "출처", "code", major="4506", readonly=True, width=80),
    F("expire_date", "만료일", "date", readonly=True, width=100),
    F("days_left", "남은 일수", "int", readonly=True, width=70),
    F("gov_wpq_no", "근거 WPQ", readonly=True, width=130),
    F("retest_plan_date", "재시험 예정일", "date", width=100),
]
HIST_COLS = [
    F("at", "일시", "datetime", readonly=True, width=130),
    F("process", "프로세스", "code", major="4501", readonly=True, width=80),
    F("event", "사건", "code", major="4516", readonly=True, width=90),
    F("from_state", "이전 상태", "code", major="4503", readonly=True, width=80),
    F("to_state", "이후 상태", "code", major="4503", readonly=True, width=80),
    F("last_used_date", "마지막 사용일", "date", readonly=True, width=100),
    F("expire_date", "만료일", "date", readonly=True, width=100),
    F("reason", "사유", readonly=True, width=240),
    F("by_user_nm", "한 사람", readonly=True, width=90),
]


@screen(PID)
class WelderScreen(Screen):
    module = "wd"
    name = "용접사등록"
    kind = "입력"
    actions = [
        Action(id="wpq_add", label="WPQ 추가", scope="none", action_cd=qs.FN_WELDER_EDIT),
        Action(id="cancel", label="자격 취소", scope="rows", need="read", action_cd=qs.FN_QUAL_CANCEL,
               ask="고른 WPQ를 취소하시겠습니까? 그 프로세스에 유효 WPQ가 남지 않으면 자격이 취소 상태가 됩니다.",
               params=[F("reason", "구체적 사유", "textarea", required=True)]),
        Action(id="release", label="취소 해제", scope="rows", need="read", action_cd=qs.FN_QUAL_CANCEL,
               ask="잘못 취소한 경우에만 쓰십시오. 고른 WPQ의 취소를 해제하시겠습니까?",
               params=[F("reason", "사유", "textarea", required=True)]),
        Action(id="stop", label="정지", scope="doc", action_cd=qs.FN_WELDER_EDIT, ask="이 용접사를 정지하시겠습니까? 자격 기록은 그대로 둡니다."),
        Action(id="use", label="사용", scope="doc", action_cd=qs.FN_WELDER_EDIT, ask="이 용접사를 사용 상태로 되돌리시겠습니까?"),
        Action(id="rejudge", label="자격 다시 판정", scope="doc", action_cd=qs.FN_WELDER_EDIT),
        Action(id="card", label="자격카드 출력", scope="doc", need="read"),
    ]
    jumps = [
        Jump(id="to_status", label="용접사자격현황", target="04-05", **{"from": "head"}),
        Jump(id="to_log", label="연속성기록", target="04-06", **{"from": "head"}),
        Jump(id="to_trace", label="영향 이음 보기", target="06-01", **{"from": "head"}),
    ]
    cond = [
        plant_cond(required=False),
        F("worker_name", "성명"),
        F("emp_no", "사번"),
        F("stamp_no", "스탬프"),
        F("kind", "소속", "select", options=[{"value": "internal", "label": "내부"}, {"value": "external", "label": "외부"}]),
        F("cust_seq", "소속업체", "help", help="cust"),
        F("process", "프로세스", "code", major="4501"),
        F("qual_state", "자격 상태", "code", major="4503"),
        F("status", "용접사 상태", "code", major="4517"),
    ]
    layout = Layout(left=["list"], left_width=420)
    head = Head(key=["welder_seq"], fields=HEAD)
    tabs = [Tab(id="wpq", label="자격(WPQ)", blocks=["wpq"]), Tab(id="state", label="프로세스별 상태", blocks=["state"]),
            Tab(id="hist", label="자격 이력", blocks=["hist"])]
    sheets = [
        Sheet(id="list", label="용접사", key=["welder_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="wpq", label="자격(WPQ)", key=["wpq_seq"], columns=WPQ_COLS, row_delete=False),
        Sheet(id="state", label="프로세스별 상태", key=["process"], columns=STATE_COLS, row_add=False, row_delete=False),
        Sheet(id="hist", label="자격 이력", key=["at", "process"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("wd_wpq", "wpq_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        if key and key.get("welder_seq"):
            return self._one(ctx, int(key["welder_seq"]))
        return {"head": None, "sheets": {"list": {"rows": self._list(ctx, cond)}}}

    def _list(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        today = clock.today()
        rows = []
        for w, wk in welder_scope(ctx, cond):
            procs = sorted(set(s.scalars(select(WdWpq.process).where(WdWpq.welder_seq == w.welder_seq))))
            if cond.get("process") and cond["process"] not in procs:
                continue
            lines = [state_line(s, w, wk, p, today) for p in procs]
            if cond.get("qual_state") and not any(
                    ln["qual_state"] == cond["qual_state"] and (not cond.get("process") or ln["process"] == cond["process"]) for ln in lines):
                continue
            text = ", ".join(f"{code_name(ln['process'], session=s)} {code_name(ln['qual_state'], session=s)}" for ln in lines)
            rows.append({"welder_seq": w.welder_seq, "stamp_no": w.stamp_no, "worker_name": wk.worker_name, "emp_no": wk.emp_no,
                         "cust_name": worker_cols(s, wk)["cust_name"], "status": w.status, "qual_text": text})
        return rows

    def _one(self, ctx: ScreenContext, welder_seq: int) -> dict:
        s = ctx.session
        w = s.get(WdWelder, welder_seq)
        if w is None:
            raise NotFound("용접사가 없습니다. 다시 조회하십시오.")
        wk = need_welder_plant(ctx, w)
        today = clock.today()
        names = user_labels(s, {w.stamp_assigned_by})
        head = {"welder_seq": w.welder_seq, "worker_seq": w.worker_seq, "stamp_no": w.stamp_no, "registered_at": w.registered_at,
                "stamp_assigned_by_nm": names.get(w.stamp_assigned_by), "status": w.status, "remark": w.remark, "updated_at": w.updated_at,
                "attach_group_seq": qs.welder_wpq_group(w.welder_seq, session=s), **worker_cols(s, wk)}
        wpqs = list(s.scalars(select(WdWpq).where(WdWpq.welder_seq == w.welder_seq).order_by(WdWpq.test_date.desc(), WdWpq.wpq_seq.desc())))
        lab = user_labels(s, {p.canceled_by for p in wpqs} | {p.cancel_released_by for p in wpqs})
        files = len(att.attach_list(head["attach_group_seq"], session=s)) if head["attach_group_seq"] else 0
        wrows = []
        for p in wpqs:
            if over_ceiling(ctx, p.sec_grade):
                continue  # 8.3절: 열람 상한을 넘는 WPQ는 시트에서 가린다(상태 줄·이력은 행 단위라 거르지 않는다)
            r = {c.name: getattr(p, c.name) for c in WPQ_COLS if hasattr(p, c.name)}
            r["canceled_by_nm"], r["cancel_released_by_nm"], r["file_count"] = lab.get(p.canceled_by), lab.get(p.cancel_released_by), files
            wrows.append(r)
        procs = sorted({p.process for p in wpqs})
        states = [{k: v for k, v in state_line(s, w, wk, p, today).items() if k in {c.name for c in STATE_COLS} | {"qual_state"}} for p in procs]
        hist = list(s.scalars(select(WdQualHist).where(WdQualHist.welder_seq == w.welder_seq).order_by(WdQualHist.hist_seq.desc()).limit(500)))
        hl = user_labels(s, {h.by_user for h in hist})
        hrows = [{**{c.name: getattr(h, c.name) for c in HIST_COLS if hasattr(h, c.name)},
                  "by_user_nm": hl.get(h.by_user) or ("SYSTEM" if h.by_user is None else None)} for h in hist]
        return {"head": head, "sheets": {"wpq": {"rows": wrows}, "state": {"rows": states}, "hist": {"rows": hrows}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        require_func(ctx, qs.FN_WELDER_EDIT, "용접사·WPQ 등록")
        head = head or {}
        if not head.get("welder_seq"):
            wk = s.get(MdWorker, int(head["worker_seq"])) if head.get("worker_seq") else None
            if wk is not None:
                need_write_plant(ctx, wk.plant_seq, "용접사 등록")
            w = qs.welder_register(head, ctx.user, session=s)
        else:
            w = s.get(WdWelder, int(head["welder_seq"]))
            if w is None:
                raise NotFound("용접사가 없습니다. 다시 조회하십시오.")
            wk = need_welder_plant(ctx, w)
            need_write_plant(ctx, wk.plant_seq, "용접사 저장")
            check_updated_at(w, head.get("updated_at"))
            qs.welder_update(w, head, session=s)
        group = head.get("attach_group_seq") or None
        n_wpq = 0
        for i, r in enumerate(sheets.get("wpq") or []):
            st = r.get("_state")
            if st == "A":
                if r.get("sec_grade"):
                    need_grade(ctx, r["sec_grade"], "WPQ")  # 열람 상한을 넘는 등급으로는 만들 수 없다
                qs.wpq_create(w.welder_seq, r, ctx.user, attach_group_seq=group, row=i, session=s)
                group = group or qs.welder_wpq_group(w.welder_seq, session=s)
                n_wpq += 1
            elif st == "U":
                p = s.get(WdWpq, int(r["wpq_seq"])) if r.get("wpq_seq") else None
                if p is None or p.welder_seq != w.welder_seq:
                    raise Invalid("이미 지워졌거나 이 용접사의 WPQ가 아닙니다. 다시 조회하십시오.")
                need_grade(ctx, p.sec_grade, "WPQ")
                qs.wpq_update(p, r, session=s)
            elif st == "D":
                raise Invalid("WPQ는 지우지 않습니다. 잘못 넣었으면 [자격 취소]를 쓰십시오.")
        for r in sheets.get("state") or []:
            if r.get("_state") == "U" and r.get("process"):
                qs.retest_plan_set(w.welder_seq, r["process"], r.get("retest_plan_date"), session=s)
        s.flush()
        return {"key": {"welder_seq": w.welder_seq}, "message": f"저장했습니다. {w.stamp_no}" + (f" (WPQ {n_wpq}건 등록)" if n_wpq else "")}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        raise Invalid("용접사는 지우지 않습니다. [정지]를 쓰십시오.")

    # ---------------------------------------------------------------- 처리 버튼
    def _welder(self, ctx: ScreenContext, key: dict | None) -> tuple[WdWelder, MdWorker]:
        w = ctx.session.get(WdWelder, int((key or {}).get("welder_seq") or 0))
        if w is None:
            raise Invalid("용접사를 먼저 고르십시오.")
        return w, need_welder_plant(ctx, w)

    def _wpq_seqs(self, ctx: ScreenContext, w: WdWelder, rows: list[dict]) -> list[int]:
        """고른 WPQ 행의 키. 요청 행의 키라서 키가 고른 용접사의 WPQ인지, 열람 상한 이하인지 처리 입구에서 대조한다(저장 `U`와 같게)."""
        out = [int(r["wpq_seq"]) for r in rows if r.get("wpq_seq")]
        if not out:
            raise Invalid("[자격(WPQ)] 탭에서 WPQ 행을 고르십시오.")
        for seq in out:
            p = ctx.session.get(WdWpq, seq)
            if p is None or p.welder_seq != w.welder_seq:
                raise Invalid("이미 지워졌거나 이 용접사의 WPQ가 아닙니다. 다시 조회하십시오.")
            need_grade(ctx, p.sec_grade, "WPQ")
        return out

    def action_wpq_add(self, ctx: ScreenContext, key, rows, params) -> dict:
        row = {"_state": "A", "sec_grade": DEFAULT_GRADE, "test_kind": code("4518", "최초", session=ctx.session), "result": code("6034", "합격", session=ctx.session),
               "test_date": clock.today()}
        return {"message": "WPQ 행을 더했습니다. 값을 넣고 [저장]하십시오. 파일은 [첨부] 탭에 먼저 올립니다.", "rows": {"wpq": [row]}}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        w, wk = self._welder(ctx, key)
        need_write_plant(ctx, wk.plant_seq, "자격 취소")
        res = qs.wpq_cancel(self._wpq_seqs(ctx, w, rows), params["reason"], ctx.user, session=ctx.session)
        return {"message": f"자격을 취소했습니다({len(res)}개 프로세스). [영향 이음 보기]로 이미 용접한 이음을 확인하십시오.",
                "result": {"states": [{**r, "state": r["state"]} for r in res]}}

    def action_release(self, ctx: ScreenContext, key, rows, params) -> dict:
        w, wk = self._welder(ctx, key)
        need_write_plant(ctx, wk.plant_seq, "취소 해제")
        res = qs.wpq_release_cancel(self._wpq_seqs(ctx, w, rows), params["reason"], ctx.user, session=ctx.session)
        return {"message": f"취소를 해제했습니다({len(res)}개 프로세스).", "result": {"states": res}}

    def action_stop(self, ctx: ScreenContext, key, rows, params) -> dict:
        w, wk = self._welder(ctx, key)
        need_write_plant(ctx, wk.plant_seq, "용접사 정지")
        qs.welder_set_status(w.welder_seq, "정지", session=ctx.session)
        return {"message": f"{w.stamp_no}을(를) 정지했습니다."}

    def action_use(self, ctx: ScreenContext, key, rows, params) -> dict:
        w, wk = self._welder(ctx, key)
        need_write_plant(ctx, wk.plant_seq, "용접사 사용")
        qs.welder_set_status(w.welder_seq, "사용", session=ctx.session)
        return {"message": f"{w.stamp_no}을(를) 사용 상태로 되돌렸습니다."}

    def action_rejudge(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        w, wk = self._welder(ctx, key)
        need_write_plant(ctx, wk.plant_seq, "자격 다시 판정")
        n = ch = 0
        uid = ctx.user.user_seq
        for p in sorted(set(s.scalars(select(WdWpq.process).where(WdWpq.welder_seq == w.welder_seq)))):
            r = qs.qual_refresh(w.welder_seq, p, by_user=uid, reason="[자격 다시 판정]", session=s)
            n += 1
            ch += bool(r["changed"])
        return {"message": f"{n}개 프로세스를 다시 판정했습니다(바뀐 것 {ch}개)."}

    def action_card(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        w, wk = self._welder(ctx, key)
        today = clock.today()
        show = [{"label": "용접사", "value": f"{w.stamp_no} {wk.worker_name} ({wk.emp_no})"}]
        for p in sorted(set(s.scalars(select(WdWpq.process).where(WdWpq.welder_seq == w.welder_seq)))):
            ln = state_line(s, w, wk, p, today)
            show.append({"label": code_name(p, session=s),
                         "value": f"{code_name(ln['qual_state'], session=s)} / 마지막 사용 {ln['last_used_date'] or '-'} / 만료 {ln['expire_date'] or '-'}"})
        return {"message": "자격카드", "show": show}

    # ---------------------------------------------------------------- Jump
    def _plant_cond(self, ctx: ScreenContext, wk: MdWorker) -> dict:
        p = ctx.session.get(MdPlant, wk.plant_seq)
        return {"plant_seq": wk.plant_seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name} if p else {}

    def jump_to_status(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        w, wk = self._welder(ctx, rows[0] if rows else None)
        return {"cond": {**self._plant_cond(ctx, wk)}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        w, wk = self._welder(ctx, rows[0] if rows else None)
        return {"cond": {**self._plant_cond(ctx, wk), "welder_seq": w.welder_seq, "welder_cd": w.stamp_no, "welder_nm": wk.worker_name}}

    def jump_to_trace(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """06 7.6절: 시작 구분 `용접사`, 그 용접사, 취소한 프로세스, 기간(그 프로세스의 마지막 유효 시험일 ~ 취소일)."""
        s = ctx.session
        w, wk = self._welder(ctx, rows[0] if rows else None)
        canceled = s.scalars(select(WdWpq).where(WdWpq.welder_seq == w.welder_seq, WdWpq.status == code("4519", "취소", session=s))
                             .order_by(WdWpq.canceled_at.desc())).first()
        if canceled is None:
            raise Invalid("취소한 자격이 없습니다. [자격 취소]를 저장한 뒤에 켜집니다.")
        # "마지막 유효 시험일"(7.6절): 합격한 시험(지금 취소된 WPQ도 취소 전에는 유효했다)의 가장 늦은 시험일. 불합격 시험은 유효였던 적이 없어 뺀다
        start = s.scalar(select(WdWpq.test_date).where(WdWpq.welder_seq == w.welder_seq, WdWpq.process == canceled.process,
                                                       WdWpq.result == code("6034", "합격", session=s))
                         .order_by(WdWpq.test_date.desc()).limit(1)) or canceled.test_date
        return {"cond": {**self._plant_cond(ctx, wk), "start_kind": "용접사", "start_value": w.stamp_no, "worker_seq": wk.worker_seq,
                         "process": canceled.process, "date_from": start, "date_to": canceled.canceled_at.date() if canceled.canceled_at else None}}
