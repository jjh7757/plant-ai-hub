"""03-01 공정실적조회 (MES 03 5.13절, 6.2절, 7.1·7.18절, 8.3절) — 조회 화면. 위 시트 = 실적, 아래 탭 = 작업자·작업정지·자재투입·묶인 기록·정정 이력·송신.

- 조회조건: 공장★, 작업일(기간), 워크센터, 작업반, 공정, 작업지시번호, 생산계획번호, 프로젝트, 호기, 작업자, 실적상태(기본 작업중·종료), 송신 상태,
  ☐공정완료만, ☐수량 있는 것만, ☐자동·강제 종료만, ☐미확인만, ☐재작업만. 작업일을 비우면 기본은 오늘이다 — 다만 작업지시번호·생산계획번호·프로젝트·호기를
  준 조회(02-04 [작업실적] Jump가 `{plant_seq, erp_wo_no}`로 연다)는 날짜로 가리지 않는다(화면 틀이 조건 기본값과 Jump 조건을 합쳐 넘기므로
  정의에는 날짜 기본값을 두지 않고 서버가 기본을 건다).
- 시트의 첫 줄 합계: 건수, 작업시간, 작업공수, 생산·양품·불량수량(취소 실적은 세지 않는다).
- 행을 고르면(`select_query`) 아래 탭이 그 실적의 것으로 바뀐다. [송신]은 01 `if_outbox`의 IF-MES-03·04·05·06 행이다. 송신 상태가 `실패`인 행은 빨강으로
  보여야 하므로 `send_failed`(숨은 칸)를 준다. 다시 보내기는 01-32에서 한다(5.13절 규칙 ③).
- 데이터 권한(규칙 ②): 읽기 공장으로만 거른다. 등급으로는 거르지 않는다.
- Jump: [작업이력조회](03-02), [실적확인](03-03), [작업지시조회](02-04), [자재투입조회](03-09), [연동내역조회](01-33), 그리고 [묶인 기록] 탭의 행에서
  그 패널 화면(04-12·04-14·05-09·03-08)으로 가는 [묶인 기록 보기]. 대상 화면의 조건 이름은 추정이다(보고).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdCrew, MdItem
from ...mt import input_services as mi
from ...mt.models import MtInput
from ...sy import services as _sy
from ...wo.models import WoPlan, WoWorkorder
from .. import outbound as ob
from .. import result_services as rs
from .. import view as pv
from ..models import PpResult, PpResultWorker
from ._common import (codes_of, day_range, flag, latest_send_states, like, need_read_plant, plant_cond, to_date)

LIMIT = 2000
DEFAULT_STATUS = "3501001,3501002"  # 작업중·종료

RESULT_COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("crew_seq", "작업반", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("send_failed", "송신 실패", "check", hidden=True, readonly=True),
    F("work_date", "작업일", "date", readonly=True, width=90),
    F("result_no", "실적번호", readonly=True, width=130),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("status", "상태", "code", major="3501", readonly=True, width=60),
    F("close_kind", "종료구분", "code", major="3502", readonly=True, width=70),
    F("proc_name", "공정", readonly=True, width=90),
    F("step_no", "순서", "int", readonly=True, width=50),
    F("wc_cd", "워크센터", readonly=True, width=80),
    F("crew_cd", "작업반", readonly=True, width=80),
    F("shift_name", "조업", readonly=True, width=60),
    F("item_no", "품번", readonly=True, width=120),
    F("item_name", "품명", readonly=True, width=140),
    F("start_at", "작업시작시간", "datetime", readonly=True, width=140),
    F("end_at", "작업종료시간", "datetime", readonly=True, width=140),
    F("work_min", "작업시간(분)", "int", readonly=True, width=80),
    F("break_min", "휴게(분)", "int", readonly=True, width=70),
    F("stop_min", "정지(분)", "int", readonly=True, width=70),
    F("worker_cnt", "작업인원", "int", readonly=True, width=70),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("rep_name", "대표작업자", readonly=True, width=90),
    F("prod_qty", "생산수량", "qty", readonly=True, width=80),
    F("good_qty", "양품수량", "qty", readonly=True, width=80),
    F("bad_qty", "불량수량", "qty", readonly=True, width=80),
    F("defect_type_name", "불량유형", readonly=True, width=100),
    F("is_proc_done", "공정완료", "check", readonly=True, width=60),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("confirmed_by_name", "반장 확인", readonly=True, width=90),
    F("confirmed_at", "반장 확인 일시", "datetime", readonly=True, width=140),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("send_state_name", "송신 상태(IF-MES-03)", readonly=True, width=110),
    F("pjt_no", "프로젝트번호", readonly=True, width=120),
    F("unit_name", "호기품명", readonly=True, width=140),
    F("term_no", "단말", readonly=True, width=90),
]
WORKER_COLS = [
    F("serl", "순번", "int", hidden=True),
    F("emp_no", "사번", readonly=True, width=80),
    F("worker_name", "성명", readonly=True, width=90),
    F("role", "역할", "code", major="2506", readonly=True, width=70),
    F("is_rep", "대표", "check", readonly=True, width=50),
    F("from_at", "시작", "datetime", readonly=True, width=140),
    F("to_at", "빠진 시각", "datetime", readonly=True, width=140),
    F("break_min", "휴게", "int", readonly=True, width=60),
    F("stop_min", "정지", "int", readonly=True, width=60),
    F("work_min", "작업시간(분)", "int", readonly=True, width=80),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("other_crew", "다른 반", "check", readonly=True, width=60),
    F("added_by_name", "넣은 사람", readonly=True, width=90),
    F("welder_stamp", "용접사 스탬프", readonly=True, width=100),
    F("welder_states", "용접 자격(프로세스별 상태·만료일)", readonly=True, width=260),
]
STOP_COLS = [
    F("stop_seq", "정지", "int", hidden=True),
    F("stop_reason", "사유", "code", major="3504", readonly=True, width=110),
    F("from_at", "시작", "datetime", readonly=True, width=140),
    F("to_at", "해제", "datetime", readonly=True, width=140),
    F("stop_min", "분", "int", readonly=True, width=60),
    F("memo", "메모", readonly=True, width=200),
    F("started_by_name", "시작한 사람", readonly=True, width=90),
    F("ended_by_name", "해제한 사람", readonly=True, width=90),
]
INPUT_COLS = [
    F("input_seq", "투입", "int", hidden=True),
    F("input_kind", "투입구분", "code", major="3515", readonly=True, width=70),
    F("item_name", "자재명", readonly=True, width=140),
    F("item_no", "자재번호", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=160),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=100),
    F("tag_no", "식별표", readonly=True, width=130),
    F("piece_no", "피스", readonly=True, width=150),
    F("qty", "투입수량", "qty", readonly=True, width=80),
    F("unit_cd", "단위", readonly=True, width=50),
    F("input_at", "투입일시", "datetime", readonly=True, width=140),
    F("input_by_name", "투입한 사람", readonly=True, width=90),
    F("status", "상태", "code", major="3516", readonly=True, width=60),
    F("send_state_name", "송신 상태", readonly=True, width=80),
]
LINKED_COLS = [
    F("panel_cd", "패널", readonly=True, width=100),
    F("label", "묶인 기록", readonly=True, width=140),
    F("count", "건수", "int", readonly=True, width=60),
    F("link_program", "화면", readonly=True, width=70),
    F("link_text", "거르는 조건", readonly=True, width=260),
    F("result_no", "실적번호", "text", hidden=True),
    F("erp_wo_no", "작업지시번호", "text", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("work_date", "작업일", "date", hidden=True),
]
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("act_name", "동작", readonly=True, width=80),
    F("changes", "바뀐 칸(이전 → 이후)", readonly=True, width=400),
    F("reason", "사유", readonly=True, width=220),
    F("worker_name", "한 사람", readonly=True, width=90),
    F("src_kind", "경로", readonly=True, width=70),
    F("occurred_at", "일시", "datetime", readonly=True, width=140),
]
OUTBOX_COLS = [
    F("outbox_seq", "송신", "int", hidden=True),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("if_key", "연동키", readonly=True, width=240),
    F("seq_no", "순번", "int", readonly=True, width=60),
    F("state_name", "상태", readonly=True, width=70),
    F("try_count", "시도횟수", "int", readonly=True, width=70),
    F("last_error", "마지막오류", readonly=True, width=260),
    F("done_at", "완료일시", "datetime", readonly=True, width=140),
]

# 패널 → (대상 화면, 거르는 조건 이름)
LINK_TARGET = {"WD_WELD": "04-12", "HT_PWHT": "04-14", "QI_POINT": "05-09", "QI_NDE": "05-09", "QI_HYDRO": "05-09", "PP_CUT": "03-08"}


def _changes(before: str | None, after: str | None) -> str:
    import json

    try:
        b, a = json.loads(before or "{}"), json.loads(after or "{}")
    except ValueError:
        return ""
    keys = [k for k in a if b.get(k) != a.get(k)] or list(a)
    return ", ".join(f"{k}: {b.get(k, '')} → {a.get(k, '')}" for k in keys)[:1000]


def result_rows(s, results: list[PpResult]) -> list[dict]:
    """실적 → 시트 행(03-01). `pv.result_row`에 화면 칸(품번·품명·순서·작업반·호기품명)을 더한다."""
    items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({r.item_seq for r in results} or {-1})))}
    wos = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({r.wo_seq for r in results} or {-1})))}
    plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plan_seq.in_({r.plan_seq for r in results} or {-1})))}
    crews = {c.crew_seq: c for c in s.scalars(select(MdCrew).where(MdCrew.crew_seq.in_({r.crew_seq for r in results} or {-1})))}
    live = _sy.code("3501", "작업중", session=s)
    out = []
    for r in results:
        row = pv.result_row(s, r)
        if r.status == live:  # 열린 작업은 지금까지의 값
            calc = rs.compute(s, r, clock.now(), save=False)
            row.update(work_min=calc["work_min"], break_min=calc["break_min"], stop_min=calc["stop_min"], labor_hr=calc["labor_hr"])
        it, wo, pl, cr = items.get(r.item_seq), wos.get(r.wo_seq), plans.get(r.plan_seq), crews.get(r.crew_seq)
        row.update(plant_seq=r.plant_seq, crew_seq=r.crew_seq, item_no=it.item_no if it else None, item_name=it.item_name if it else None,
                   step_no=(wo.step_no if wo.step_no is not None else wo.rework_step) if wo else None, crew_cd=cr.crew_cd if cr else None,
                   shift_name=row["shift_kind_name"], unit_name=pl.unit_name if pl else None,
                   send_failed=row["send_state_name"] == "실패")
        row["pjt_no"] = r.pjt_no
        out.append(row)
    return out


def _total(rows: list[dict]) -> dict:
    live = [r for r in rows if r["status_name"] != "취소"]
    z = Decimal(0)
    return {"result_no": f"합계 {len(live)}건", "work_min": sum((r["work_min"] or 0) for r in live),
            "labor_hr": sum((Decimal(str(r["labor_hr"] or 0)) for r in live), z), "prod_qty": sum((Decimal(str(r["prod_qty"] or 0)) for r in live), z),
            "good_qty": sum((Decimal(str(r["good_qty"] or 0)) for r in live), z), "bad_qty": sum((Decimal(str(r["bad_qty"] or 0)) for r in live), z),
            "row_count": len(live)}


def _worker_tab(s, r: PpResult) -> list[dict]:
    rows = pv.worker_rows(s, r)
    role_weld = _sy.code("2506", "용접사", session=s) if _has_role(s) else None
    for w in rows:
        w["welder_stamp"] = w["welder_states"] = None
        if role_weld is None or w["role"] != role_weld:
            continue
        try:
            from ...wd import services as wd_s

            log = wd_s.welder_log(w["worker_seq"], session=s) or {}
        except NotImplementedError:
            continue
        w["welder_stamp"] = log.get("stamp")
        w["welder_states"] = "; ".join(f"{x.get('process')} {x.get('state')}" + (f" ~{x['expire_date']}" if x.get("expire_date") else "")
                                       for x in log.get("states") or [])
    return rows


def _has_role(s) -> bool:
    try:
        _sy.code("2506", "용접사", session=s)
        return True
    except LookupError:
        return False


def _linked_tab(s, r: PpResult, plant_seq: int) -> list[dict]:
    wo = s.get(WoWorkorder, r.wo_seq)
    n, details, warns = rs.linked_total(s, r)
    rows = []
    for d in details:
        prog = LINK_TARGET.get(d["panel_cd"])
        text = {"WD_WELD": f"실적번호 {r.result_no}", "HT_PWHT": f"실적번호 {r.result_no}(장입·출로한 차지)",
                "PP_CUT": f"절단 실적번호 {r.result_no}"}.get(d["panel_cd"], f"작업지시 {wo.erp_wo_no if wo else ''}")
        rows.append({"panel_cd": d["panel_cd"], "label": d["label"], "count": d["count"], "link_program": prog, "link_text": text,
                     "result_no": r.result_no, "erp_wo_no": wo.erp_wo_no if wo else None, "plant_seq": plant_seq, "work_date": r.work_date})
    for w in warns:
        rows.append({"panel_cd": "", "label": w, "count": 0, "link_program": None, "link_text": None, "result_no": r.result_no,
                     "erp_wo_no": wo.erp_wo_no if wo else None, "plant_seq": plant_seq, "work_date": r.work_date})
    return rows


@screen("03-01")
class ResultQueryScreen(Screen):
    module = "pp"
    name = "공정실적조회"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("work_date_from", "작업일(부터)", "date"), F("work_date_to", "작업일(까지)", "date"),
        F("wc_seq", "워크센터", "help", help="wc"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("proc_seq", "공정", "help", help="proc"),
        F("erp_wo_no", "작업지시번호"), F("erp_plan_no", "생산계획번호"),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"),
        F("worker_seq", "작업자", "help", help="worker"),
        F("status", "실적상태", "multi", major="3501", default=DEFAULT_STATUS),
        F("send_state", "송신 상태", "code", major="1516"),
        F("proc_done_only", "공정완료만", "check"), F("qty_only", "수량 있는 것만", "check"),
        F("auto_force_only", "자동·강제 종료만", "check"), F("unconfirmed_only", "미확인만", "check"),
        F("rework_only", "재작업만", "check"),
    ]
    sheets = [
        Sheet(id="results", label="실적", key=["result_seq"], columns=RESULT_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="workers", label="작업자", key=["serl"], columns=WORKER_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="stops", label="작업정지", key=["stop_seq"], columns=STOP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="inputs", label="자재투입", key=["input_seq"], columns=INPUT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="linked", label="묶인 기록", key=["panel_cd", "label"], columns=LINKED_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="hist", label="정정 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="outbox", label="송신", key=["outbox_seq"], columns=OUTBOX_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [
        Tab(id="workers", label="작업자", blocks=["workers"]), Tab(id="stops", label="작업정지", blocks=["stops"]),
        Tab(id="inputs", label="자재투입", blocks=["inputs"]), Tab(id="linked", label="묶인 기록", blocks=["linked"]),
        Tab(id="hist", label="정정 이력", blocks=["hist"]), Tab(id="outbox", label="송신", blocks=["outbox"]),
    ]
    jumps = [
        Jump(id="to_events", label="작업이력조회", target="03-02", from_="results"),
        Jump(id="to_confirm", label="실적확인", target="03-03", from_="results"),
        Jump(id="to_wo", label="작업지시조회", target="02-04", from_="results"),
        Jump(id="to_inputs", label="자재투입조회", target="03-09", from_="results"),
        Jump(id="to_if_log", label="연동내역조회", target="01-33", from_="results"),
        Jump(id="to_linked", label="묶인 기록 보기", target="04-12", from_="linked"),
    ]

    # ------------------------------------------------------------ 조회
    def _select(self, ctx: ScreenContext, cond: dict):
        s = ctx.session
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        q = select(PpResult).where(PpResult.plant_seq == plant)
        d0, d1 = to_date(cond.get("work_date_from")), to_date(cond.get("work_date_to"))
        anchored = any(cond.get(k) for k in ("erp_wo_no", "erp_plan_no", "pjt_no", "unit_no"))
        if d0 is None and d1 is None and not anchored:
            d0 = d1 = clock.today()  # 작업일 기본 오늘
        if d0:
            q = q.where(PpResult.work_date >= d0)
        if d1:
            q = q.where(PpResult.work_date <= d1)
        for col in ("wc_seq", "crew_seq", "proc_seq"):
            if cond.get(col):
                q = q.where(getattr(PpResult, col) == cond[col])
        if cond.get("erp_wo_no"):
            q = q.where(PpResult.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.erp_wo_no.like(like(cond["erp_wo_no"])))))
        if cond.get("erp_plan_no"):
            q = q.where(PpResult.plan_seq.in_(select(WoPlan.plan_seq).where(WoPlan.erp_plan_no.like(like(cond["erp_plan_no"])))))
        for col in ("pjt_no", "unit_no"):
            if cond.get(col):
                q = q.where(getattr(PpResult, col).like(like(cond[col])))
        if cond.get("worker_seq"):
            q = q.where(PpResult.result_seq.in_(select(PpResultWorker.result_seq).where(PpResultWorker.worker_seq == cond["worker_seq"])))
        q = q.where(PpResult.status.in_(codes_of(cond.get("status")) or DEFAULT_STATUS.split(",")))
        if flag(cond, "proc_done_only"):
            q = q.where(PpResult.is_proc_done == True)  # noqa: E712
        if flag(cond, "qty_only"):
            q = q.where(PpResult.prod_qty > 0)
        if flag(cond, "auto_force_only"):
            q = q.where(PpResult.close_kind.in_([_sy.code("3502", "자동종료", session=s), _sy.code("3502", "강제종료", session=s)]))
        if flag(cond, "unconfirmed_only"):
            q = q.where(PpResult.confirmed_at.is_(None), PpResult.status == _sy.code("3501", "종료", session=s))
        if flag(cond, "rework_only"):
            q = q.where(PpResult.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.work_kind == _sy.code("6011", "재작업", session=s))))
        return q.order_by(PpResult.work_date.desc(), PpResult.start_at.desc(), PpResult.result_seq.desc()).limit(LIMIT)

    def _detail(self, ctx: ScreenContext, result_seq: int) -> dict:
        s = ctx.session
        r = s.get(PpResult, result_seq)
        if r is None:
            raise NotFound("없는 실적입니다. 다시 조회하십시오.")
        need_read_plant(ctx, r.plant_seq)
        d = pv.result_detail(s, r)
        inputs = mi.input_rows(s, select(MtInput).where(MtInput.result_seq == r.result_seq).order_by(MtInput.input_seq))
        hist = [{**h, "changes": _changes(h["before_json"], h["after_json"])} for h in d["hist"]]
        return {"head": None, "sheets": {
            "workers": {"rows": _worker_tab(s, r)}, "stops": {"rows": d["stops"]}, "inputs": {"rows": inputs},
            "linked": {"rows": _linked_tab(s, r, r.plant_seq)}, "hist": {"rows": hist}, "outbox": {"rows": d["outbox"]}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("result_seq"):
            return self._detail(ctx, int(key["result_seq"]))
        results = list(s.scalars(self._select(ctx, cond)))
        rows = result_rows(s, results)
        if cond.get("send_state"):
            want = _sy.code_name(cond["send_state"], session=s)
            rows = [r for r in rows if r["send_state_name"] == want]
        empty = {"rows": []}
        return {"head": None, "sheets": {"results": {"rows": rows, "total": _total(rows)}, **{k: empty for k in (
            "workers", "stops", "inputs", "linked", "hist", "outbox")}}}

    # ------------------------------------------------------------ Jump
    def _first(self, rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("실적을 먼저 고르십시오.")
        return rows[0]

    def jump_to_events(self, ctx, rows):
        r = self._first(rows)
        return {"program_id": "03-02", "cond": {"plant_seq": r.get("plant_seq"), "result_no": r.get("result_no"),
                                               "event_from": r.get("work_date"), "event_to": clock.today()}}

    def jump_to_confirm(self, ctx, rows):
        r = self._first(rows)
        return {"program_id": "03-03", "cond": {"plant_seq": r.get("plant_seq"), "crew_seq": r.get("crew_seq"),
                                               "work_date_from": r.get("work_date"), "work_date_to": r.get("work_date"), "unconfirmed_only": False}}

    def jump_to_wo(self, ctx, rows):
        r = self._first(rows)
        return {"program_id": "02-04", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}

    def jump_to_inputs(self, ctx, rows):
        r = self._first(rows)
        return {"program_id": "03-09", "cond": {"plant_seq": r.get("plant_seq"), "result_no": r.get("result_no"), "view": "작업지시별"}}

    def jump_to_if_log(self, ctx, rows):
        r = self._first(rows)
        d = to_date(r.get("work_date")) or clock.today()
        return {"program_id": "01-33", "cond": {"if_key": r.get("result_no"), "log_from": d, "log_to": clock.today()}}

    def jump_to_linked(self, ctx, rows):
        r = self._first(rows)
        prog = r.get("link_program")
        if not prog:
            raise Invalid("이 줄은 가는 화면이 없습니다.")
        c: dict = {"plant_seq": r.get("plant_seq")}
        if prog in ("04-12", "04-14"):
            c["result_no"] = r.get("result_no")
        elif prog == "05-09":
            c["erp_wo_no"] = r.get("erp_wo_no")
        else:  # 03-08: 절단일로 거른다
            d = to_date(r.get("work_date"))
            c.update(cut_from=d, cut_to=d)
        return {"program_id": prog, "cond": c}
