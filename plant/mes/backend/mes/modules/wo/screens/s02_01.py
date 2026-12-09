"""02-01 작업지시접수 (MES 02 5.1절, 6.2·6.3·6.5절, 7.12절, 8.3절) — 조회·처리 화면. 이 화면에서 고칠 것은 없다(원천은 ERP).

- 머리 띠: 받은 뒤 보류 중인 IF-MES-02·08 건수(01 `if_outbox`의 방향 `받음`·상태 `보류` 중 사유 머리가 `기준정보 대기`·`작업지시 없음`).
  화면 틀에 띠 부품이 없어 시트 `badge` 한 줄로 준다(01-32의 건수 배지와 같은 방식). [연동대기열조회] Jump가 01-32를 연다.
- 탭 [접수 대기] = 상태 `접수`인 작업지시. 미배분 경고는 `WO-NOT-DISPATCHED`와 같은 조건(ERP 작업예정일 − `wo.dispatch_lead_days` ≤ 오늘).
  재작업지시의 행 배경색·처리결과의 색은 화면 틀에 행 색 부품이 없어 `작업구분`·`처리결과` 열의 값으로만 보인다.
- 탭 [수신 기록] = `wo_recv_log`, [생산계획] = `wo_plan`(작업지시 상태별 건수, 예 `완료 3 / 진행 1 / 배분 2`).
- 수신일 기본은 최근 7일: 화면 틀에 "오늘 − 7일" 기본값 낱말이 없어 `수신일(부터)`가 비면 서버가 오늘 − 7일로 본다.
- ☐접수(미배분)만: [수신 기록]은 지금 `접수`인 작업지시의 기록만, [생산계획]은 `접수` 작업지시가 있는 계획만 보인다.
- 데이터 권한(8.3절): 공장은 읽기 공장, 등급이 열람 상한보다 높은 작업지시·계획·기록은 보이지 않는다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ...ifm.models import IfOutbox
from ...ifm.services import dir_cd, state_cd
from ...md.models import MdItem, MdRouting
from ...sy import services as _sy
from ..models import WoPlan, WoRecvLog, WoWorkorder
from ._common import flag, need_read_plant, plant_cond, scope, to_date

PID = "02-01"
LIMIT = 2000
HOLD_PREFIXES = ("기준정보 대기", "작업지시 없음")

BADGE_COLS = [
    F("held_count", "보류 중(IF-MES-02·08)", "int", readonly=True, width=150),
    F("held_master", "기준정보 대기", "int", readonly=True, width=100),
    F("held_wo", "작업지시 없음", "int", readonly=True, width=100),
]
WAIT_COLS = [
    F("sel", "선택", "check", width=45),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("work_kind", "작업구분", "code", major="6011", readonly=True, width=75),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=90),
    F("step_no", "순서", "int", readonly=True, width=50),
    F("is_last_proc", "최종공정", "check", readonly=True, width=60),
    F("item_no", "품번", readonly=True, width=170),
    F("item_name", "품명", readonly=True, width=160),
    F("spec", "규격", readonly=True, width=110),
    F("unit_name", "호기품명", readonly=True, width=160),
    F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("erp_plan_no", "생산계획번호", readonly=True, width=110),
    F("erp_wc_seq", "워크센터(ERP)", "help", help="wc", readonly=True, width=100),
    F("erp_work_date", "작업예정일(ERP)", "date", readonly=True, width=100),
    F("due_date", "납기일", "date", readonly=True, width=95),
    F("wo_qty", "지시수량", "qty", readonly=True, width=70),
    F("is_stopped", "중단", "check", readonly=True, width=45),
    F("orig_wo_no", "원작업지시번호", readonly=True, width=110),
    F("ncr_no", "원부적합번호", readonly=True, width=110),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=65),
    F("first_recv_at", "수신일시", "datetime", readonly=True, width=140),
    F("not_dispatched", "미배분 경고", readonly=True, width=90),
]
RECV_COLS = [
    F("recv_seq", "기록", "int", hidden=True),
    F("received_at", "수신일시", "datetime", readonly=True, width=140),
    F("if_no", "인터페이스", readonly=True, width=85),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("seq_no", "통지 순번", "int", readonly=True, width=65),
    F("recv_kinds", "수신구분", readonly=True, width=110),
    F("result", "처리결과", "code", major="2504", readonly=True, width=70),
    F("http_status", "응답", "int", readonly=True, width=50),
    F("err_code", "오류 코드", readonly=True, width=100),
    F("message", "내용", readonly=True, width=280),
    F("changed_cols", "바뀐 칸", readonly=True, width=240),
    F("request_id", "요청ID", readonly=True, width=250),
]
PLAN_COLS = [
    F("plan_seq", "생산계획", "int", hidden=True),
    F("erp_plan_no", "생산계획번호", readonly=True, width=110),
    F("item_no", "품번", readonly=True, width=170),
    F("item_name", "품명", readonly=True, width=160),
    F("routing_text", "공정흐름", readonly=True, width=80),
    F("plan_qty", "계획수량", "qty", readonly=True, width=70),
    F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("pjt_name", "프로젝트명", readonly=True, width=180),
    F("cust_name", "매출처명", readonly=True, width=120),
    F("unit_no", "호기번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=160),
    F("unit_due_date", "호기 납품예정일", "date", readonly=True, width=100),
    F("wbs_no", "WBS 번호", readonly=True, width=70),
    F("wbs_name", "WBS 이름", readonly=True, width=160),
    F("drawing_no", "도면번호", readonly=True, width=150),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=65),
    F("wo_counts", "작업지시", readonly=True, width=180),
    F("first_recv_at", "첫 수신일시", "datetime", readonly=True, width=140),
    F("last_recv_at", "최근 수신일시", "datetime", readonly=True, width=140),
]
STATUS_ORDER = ("완료", "공정완료", "진행", "배분", "접수", "취소")


def _range(cond: dict) -> tuple[datetime, datetime]:
    d_to = to_date(cond.get("recv_to")) or clock.today()
    d_from = to_date(cond.get("recv_from")) or (d_to - timedelta(days=7))
    if d_from > d_to:
        raise Invalid("수신일(부터)가 수신일(까지)보다 늦습니다.")
    return datetime.combine(d_from, time(0)), datetime.combine(d_to, time(0)) + timedelta(days=1)


@screen(PID)
class WoReceiptScreen(Screen):
    module = "wo"
    name = "작업지시접수"
    kind = "처리"
    cond = [
        plant_cond(required=True),
        F("recv_from", "수신일(부터)", "date"),
        F("recv_to", "수신일(까지)", "date", default="today"),
        F("work_kind", "작업구분", "code", major="6011"),
        F("recv_kind", "수신구분", "code", major="2503", tab="recv"),
        F("result", "처리결과", "code", major="2504", tab="recv"),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("proc_seq", "공정", "help", help="proc"),
        F("erp_plan_no", "생산계획번호"),
        F("erp_wo_no", "작업지시번호"),
        F("only_open", "접수(미배분)만", "check"),
    ]
    tabs = [Tab(id="wait", label="접수 대기", blocks=["wait"]), Tab(id="recv", label="수신 기록", blocks=["recv"]),
            Tab(id="plan", label="생산계획", blocks=["plan"])]
    sheets = [
        Sheet(id="badge", label="보류 중", key=[], columns=BADGE_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="wait", label="접수 대기", key=["wo_seq"], columns=WAIT_COLS, row_add=False, row_delete=False),
        Sheet(id="recv", label="수신 기록", key=["recv_seq"], columns=RECV_COLS, editable=False, row_add=False,
              row_delete=False, dblclick_jump="to_log"),
        Sheet(id="plan", label="생산계획", key=["plan_seq"], columns=PLAN_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    jumps = [
        Jump(id="to_dispatch", label="작업지시배분", target="02-02", from_="wait"),
        Jump(id="to_query", label="작업지시조회", target="02-04", from_="wait"),
        Jump(id="to_queue", label="연동대기열조회", target="01-32", from_="badge"),
        Jump(id="to_log", label="연동내역조회", target="01-33", from_="recv"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        sc = scope(ctx)
        frm, to = _range(cond)
        only_open = flag(cond, "only_open")
        received = _sy.code("2501", "접수", session=s)
        wos = self._wos(s, cond, plant, sc.grades)
        wait = [w for w in wos if w.status == received and frm <= w.first_recv_at < to]
        open_seqs = {w.wo_seq for w in wos if w.status == received}
        return {"head": None, "sheets": {
            "badge": {"rows": [self._badge(s)]},
            "wait": {"rows": self._wait_rows(s, wait)},
            "recv": {"rows": self._recv_rows(s, cond, plant, sc.grades, frm, to, open_seqs if only_open else None)},
            "plan": {"rows": self._plan_rows(s, cond, plant, sc.grades, frm, to, only_open)},
        }}

    def _wos(self, s, cond: dict, plant: int, grades: list[str]) -> list[WoWorkorder]:
        q = select(WoWorkorder).where(WoWorkorder.plant_seq == plant, WoWorkorder.sec_grade.in_(grades or ["-"]))
        if cond.get("work_kind"):
            q = q.where(WoWorkorder.work_kind == cond["work_kind"])
        if cond.get("pjt_no"):
            q = q.where(WoWorkorder.pjt_no.contains(str(cond["pjt_no"]).strip()))
        if cond.get("unit_no"):
            q = q.where(WoWorkorder.unit_no.contains(str(cond["unit_no"]).strip()))
        if cond.get("proc_seq"):
            q = q.where(WoWorkorder.proc_seq == cond["proc_seq"])
        if cond.get("erp_wo_no"):
            q = q.where(WoWorkorder.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))
        if cond.get("erp_plan_no"):
            q = q.join(WoPlan, WoPlan.plan_seq == WoWorkorder.plan_seq).where(
                WoPlan.erp_plan_no.contains(str(cond["erp_plan_no"]).strip()))
        return list(s.scalars(q.order_by(WoWorkorder.erp_wo_no).limit(LIMIT)))

    def _badge(self, s) -> dict:
        base = select(IfOutbox).where(IfOutbox.direction == dir_cd("받음"), IfOutbox.state == state_cd("보류"),
                                      IfOutbox.if_no.in_(["IF-MES-02", "IF-MES-08"]))
        rows = list(s.scalars(base))
        master = sum(1 for r in rows if (r.hold_reason or "").startswith(HOLD_PREFIXES[0]))
        wo = sum(1 for r in rows if (r.hold_reason or "").startswith(HOLD_PREFIXES[1]))
        return {"held_count": master + wo, "held_master": master, "held_wo": wo}

    def _wait_rows(self, s, wos: list[WoWorkorder]) -> list[dict]:
        lead = _sy.env_int("wo.dispatch_lead_days", 3, session=s)
        today = clock.today()
        plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plan_seq.in_({w.plan_seq for w in wos} or [-1])))}
        items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({w.item_seq for w in wos} or [-1])))}
        origs = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(
            WoWorkorder.wo_seq.in_({w.orig_wo_seq for w in wos if w.orig_wo_seq} or [-1])))}
        rows = []
        for w in sorted(wos, key=lambda x: (x.erp_work_date, x.erp_wo_no)):
            p, it = plans.get(w.plan_seq), items.get(w.item_seq)
            rows.append({
                "sel": False, "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "erp_wo_no": w.erp_wo_no, "work_kind": w.work_kind,
                "proc_seq": w.proc_seq, "step_no": w.step_no, "is_last_proc": w.is_last_proc,
                "item_no": it.item_no if it else None, "item_name": it.item_name if it else None, "spec": it.spec if it else None,
                "unit_name": p.unit_name if p else None, "pjt_no": w.pjt_no, "erp_plan_no": p.erp_plan_no if p else None,
                "erp_wc_seq": w.erp_wc_seq, "erp_work_date": w.erp_work_date, "due_date": w.due_date, "wo_qty": w.wo_qty,
                "is_stopped": w.is_stopped, "orig_wo_no": origs.get(w.orig_wo_seq), "ncr_no": w.ncr_no,
                "sec_grade": w.sec_grade, "first_recv_at": w.first_recv_at,
                "not_dispatched": "미배분" if w.erp_work_date - timedelta(days=lead) <= today else None,
            })
        fill_help(s, rows, "proc_seq", "proc")
        fill_help(s, rows, "erp_wc_seq", "wc")
        return rows

    def _recv_rows(self, s, cond: dict, plant: int, grades: list[str], frm: datetime, to: datetime,
                   open_seqs: set[int] | None) -> list[dict]:
        q = select(WoRecvLog).where(WoRecvLog.received_at >= frm, WoRecvLog.received_at < to)
        if cond.get("recv_kind"):
            q = q.where(WoRecvLog.recv_kinds.contains(_sy.code_name(cond["recv_kind"], session=s) or "-"))
        if cond.get("result"):
            q = q.where(WoRecvLog.result == cond["result"])
        if cond.get("erp_wo_no"):
            q = q.where(WoRecvLog.erp_wo_no.contains(str(cond["erp_wo_no"]).strip()))
        logs = list(s.scalars(q.order_by(WoRecvLog.recv_seq.desc()).limit(LIMIT)))
        wos = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(
            WoWorkorder.wo_seq.in_({lg.wo_seq for lg in logs if lg.wo_seq} or [-1])))}
        rows = []
        for lg in logs:
            w = wos.get(lg.wo_seq) if lg.wo_seq else None
            if w is not None:
                if w.plant_seq != plant or w.sec_grade not in grades:
                    continue
                if cond.get("work_kind") and w.work_kind != cond["work_kind"]:
                    continue
                if cond.get("proc_seq") and w.proc_seq != cond["proc_seq"]:
                    continue
            elif lg.plant_seq not in (None, plant):
                continue
            if open_seqs is not None and lg.wo_seq not in open_seqs:
                continue
            rows.append({c.name: getattr(lg, c.name, None) for c in RECV_COLS})
        return rows

    def _plan_rows(self, s, cond: dict, plant: int, grades: list[str], frm: datetime, to: datetime,
                   only_open: bool) -> list[dict]:
        q = select(WoPlan).where(WoPlan.plant_seq == plant, WoPlan.sec_grade.in_(grades or ["-"]),
                                 or_(WoPlan.last_recv_at >= frm, WoPlan.first_recv_at >= frm), WoPlan.first_recv_at < to)
        if cond.get("erp_plan_no"):
            q = q.where(WoPlan.erp_plan_no.contains(str(cond["erp_plan_no"]).strip()))
        if cond.get("pjt_no"):
            q = q.where(WoPlan.pjt_no.contains(str(cond["pjt_no"]).strip()))
        if cond.get("unit_no"):
            q = q.where(WoPlan.unit_no.contains(str(cond["unit_no"]).strip()))
        plans = list(s.scalars(q.order_by(WoPlan.erp_plan_no).limit(LIMIT)))
        counts: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq.in_([p.plan_seq for p in plans] or [-1]))):
            counts[w.plan_seq][_sy.code_name(w.status, session=s) or ""] += 1
        items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({p.item_seq for p in plans} or [-1])))}
        routings = {r.routing_seq: r for r in s.scalars(select(MdRouting).where(
            MdRouting.routing_seq.in_({p.routing_seq for p in plans} or [-1])))}
        rows = []
        for p in plans:
            c = counts.get(p.plan_seq, {})
            if only_open and not c.get("접수"):
                continue
            it, rt = items.get(p.item_seq), routings.get(p.routing_seq)
            rows.append({
                "plan_seq": p.plan_seq, "erp_plan_no": p.erp_plan_no, "item_no": it.item_no if it else None,
                "item_name": it.item_name if it else None, "routing_text": f"{rt.routing_cd} {rt.routing_rev}" if rt else None,
                "plan_qty": p.plan_qty, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "cust_name": p.cust_name,
                "unit_no": p.unit_no, "unit_name": p.unit_name, "unit_due_date": p.unit_due_date, "wbs_no": p.wbs_no,
                "wbs_name": p.wbs_name, "drawing_no": p.drawing_no, "sec_grade": p.sec_grade,
                "wo_counts": " / ".join(f"{n} {c[n]}" for n in STATUS_ORDER if c.get(n)),
                "first_recv_at": p.first_recv_at, "last_recv_at": p.last_recv_at,
            })
        return rows

    # ---------- Jump ----------
    def _chosen(self, rows: list[dict]) -> list[dict]:
        picked = [r for r in rows if r.get("sel") in (True, 1, "1", "true")] or rows
        if not picked:
            raise Invalid("작업지시를 고르십시오.")
        return picked

    def jump_to_dispatch(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[작업지시배분]: 고른 접수 행을 02-02 왼쪽 시트에 넣어 연다(02-02의 숨은 조회조건 `wo_seqs`)."""
        picked = self._chosen(rows)
        return {"program_id": "02-02", "cond": {"plant_seq": picked[0].get("plant_seq"), "status": "접수",
                                                "wo_seqs": ",".join(str(r["wo_seq"]) for r in picked if r.get("wo_seq"))}}

    def jump_to_query(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._chosen(rows)[0]
        return {"program_id": "02-04", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}

    def jump_to_queue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[연동대기열조회]: 01-32를 받음·보류로 연다(생성일자는 넓게)."""
        return {"program_id": "01-32", "cond": {"direction": dir_cd("받음"), "state": state_cd("보류"),
                                                "created_from": "2000-01-01", "created_to": clock.today().isoformat()}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """요청ID를 누르면 01-33(그날, 그 작업지시번호의 연동내역)."""
        if not rows:
            raise Invalid("수신 기록을 고르십시오.")
        r = rows[0]
        at = r.get("received_at")
        d = (at if isinstance(at, datetime) else datetime.fromisoformat(str(at))).date() if at else clock.today()
        return {"program_id": "01-33", "cond": {"log_from": d.isoformat(), "log_to": d.isoformat(),
                                                "if_no": r.get("if_no"), "if_key": r.get("erp_wo_no")}}
