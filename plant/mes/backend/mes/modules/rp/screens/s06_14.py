"""06-14 호기별제작진행 (MES 06 5.14절, 7.17절, 8.3절). MES 기록(작업지시·이음·검사)으로 만든 제작 진행 **조회**다. 프로젝트 진척률·납기 판정은 PMS가 한다.

- 위 시트 `units` = 호기, 가운데 시트 `wbs` = 같은 호기 안의 같은 작업 키(`wbs_key`)를 가진 생산계획 묶음, 아래 시트 `plans` = 생산계획(공정 띠 포함).
  호기 줄을 고르면(`select_query`, `key={unit_no}`) 가운데·아래 시트만 그 호기의 것으로 다시 채운다. 고르지 않은 조회에서는 프로젝트의 모든 호기를 보인다.
- 작업지시 완료 수는 02-05와 같게 **재작업지시(와 취소)를 분자·분모에서 뺀다**(규칙 ①). ☐재작업 제외(기본 켬)를 끄면 재작업지시를 분자·분모에 넣는다 —
  그때는 지난 날도 집계가 아니라 원본에서 되짚어 센다(집계는 재작업을 뺀 값만 저장하기 때문이다).
- 기준일이 오늘 이후면 원본에서 계산하고, 지난 날이면 `rp_plan_day`·`rp_unit_day`를 읽는다(7.17절). 공정 띠·WBS 이름·생산 Lot은 원본에서 그날 상태로 읽는다.
- 데이터 권한(8.3절): 조회조건의 공장이 읽기 공장이 아니면 403.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...md.models import MdItem
from ...sy import services as _sy
from ...wo.models import WoPlan, WoWorkorder
from ...wo.services import wo_siblings
from ..calc_services import Snap, pct, plan_rows, unit_rows
from ._common import (
    base_day, flag, is_live, need_read_plant, plant_cond, proc_map, stored_plan_rows, stored_unit_rows,
)

PID = "06-14"

UNIT_COLS = [
    F("unit_no", "호기번호", readonly=True, width=110),
    F("plant_seq", "공장", "int", hidden=True),
    F("pjt_no", "프로젝트", hidden=True),
    F("base_date", "기준일", "date", hidden=True),
    F("unit_name", "호기품명", readonly=True, width=200),
    F("plan_cnt", "생산계획 수", "int", readonly=True, width=80),
    F("wo_text", "작업지시(완료/전체)", readonly=True, width=110),
    F("progress_pct", "진행률(%)", "rate", readonly=True, width=80),
    F("wo_in_progress", "진행", "int", readonly=True, width=50),
    F("wo_dispatched", "배분", "int", readonly=True, width=50),
    F("wo_received", "접수", "int", readonly=True, width=50),
    F("wo_rework", "재작업지시", "int", readonly=True, width=80),
    F("joint_text", "이음(용접/전체)", readonly=True, width=100),
    F("judge_text", "판정(합격·불합격/대상)", readonly=True, width=170),
    F("open_ncr", "미결 부적합", "int", readonly=True, width=80),
    F("book_text", "데이터북(상태·Rev·막음)", readonly=True, width=170),
    F("due_date", "납품예정일", "date", readonly=True, width=95),
]
WBS_COLS = [
    F("wbs_key", "작업 키", hidden=True),
    F("unit_no", "호기", readonly=True, width=100),
    F("wbs_label", "WBS", readonly=True, width=260),
    F("plan_cnt", "생산계획 수", "int", readonly=True, width=80),
    F("wo_text", "작업지시(완료/전체)", readonly=True, width=110),
    F("progress_pct", "진행률(%)", "rate", readonly=True, width=80),
]
PLAN_COLS = [
    F("plan_seq", "생산계획", "int", hidden=True),
    F("erp_plan_no", "생산계획번호", readonly=True, width=120),
    F("item_name", "품명", readonly=True, width=170),
    F("routing_text", "공정흐름", readonly=True, width=90),
    F("strip", "공정 띠", readonly=True, width=300),
    F("lot_text", "생산 Lot·상태", readonly=True, width=150),
    F("joint_text", "이음 진행", readonly=True, width=300),
    F("open_ncr", "미결 부적합", "int", readonly=True, width=80),
    F("trv_status", "이동표", readonly=True, width=70),
    F("parent_wo", "상위 투입", readonly=True, width=110),
]


def _incl_rework(snap: Snap, row: dict) -> dict:
    """☐재작업 제외를 끈 계획 줄: 재작업지시(취소 제외)를 작업지시 수·완료 수에 넣는다."""
    rw = [w for w in row["wo_list"] if snap.is_rework(w) and snap.state(w) not in (None, "취소")]
    total, done = row["wo_total"] + len(rw), row["wo_done"] + sum(1 for w in rw if snap.state(w) == "완료")
    return {**row, "wo_total": total, "wo_done": done, "progress_pct": pct(done, total) or Decimal("0.0")}


def _unit_incl_rework(urow: dict, prows: list[dict]) -> dict:
    total, done = sum(p["wo_total"] for p in prows), sum(p["wo_done"] for p in prows)
    return {**urow, "wo_total": total, "wo_done": done, "progress_pct": pct(done, total) or Decimal("0.0")}


def _joint_text(r: dict) -> str:
    return (f"용접 {r['joint_welded']}/{r['joint_total']} · 판정 {r['joint_judged']}/{r['joint_total']} · "
            f"합격 {r['joint_pass']} · 불합격 {r['joint_fail']}") if r["joint_total"] else ""


@screen(PID)
class UnitProgressScreen(Screen):
    module = "rp"
    name = "호기별제작진행"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("base_date", "기준일", "date", required=True, default="today"),
        F("pjt_no", "프로젝트", required=True),
        F("unit_no", "호기"),
        F("exclude_rework", "재작업 제외", "check", default=True),
    ]
    sheets = [
        Sheet(id="units", label="호기", key=["unit_no"], columns=UNIT_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="wbs", label="작업 묶음", key=["unit_no", "wbs_key"], columns=WBS_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="plans", label="생산계획", key=["plan_seq"], columns=PLAN_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True),
    ]
    jumps = [
        Jump(id="to_progress", label="작업지시진행조회", target="02-05", from_="units"),
        Jump(id="to_book", label="데이터북조립", target="06-08", from_="units"),
        Jump(id="to_back", label="역추적", target="06-02", from_="units"),
        Jump(id="to_joints", label="이음현황조회", target="04-11", from_="units"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        pjt = (cond.get("pjt_no") or "").strip()
        if not pjt:
            raise Invalid("프로젝트를 넣으십시오.")
        day = base_day(cond)
        excl = flag(cond, "exclude_rework", True)
        snap = Snap(s, plant, day)
        if is_live(day) or not excl:  # 원본에서 계산
            prows = plan_rows(snap)
            urows = unit_rows(snap, prows)
            if not excl:
                by_unit = defaultdict(list)
                prows = [_incl_rework(snap, p) for p in prows]
                for p in prows:
                    by_unit[p["unit_no"]].append(p)
                urows = [_unit_incl_rework(u, by_unit[u["unit_no"]]) for u in urows]
        else:
            prows, urows = stored_plan_rows(s, plant, day), stored_unit_rows(s, plant, day)
        urows = [u for u in urows if u["pjt_no"] == pjt and (not cond.get("unit_no") or u["unit_no"] == cond["unit_no"].strip())]
        units = {u["unit_no"] for u in urows}
        prows = [p for p in prows if p["unit_no"] in units]
        plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plant_seq == plant, WoPlan.pjt_no == pjt))}
        unit_text: dict[str, dict] = {}
        for p in plans.values():
            u = unit_text.setdefault(p.unit_no or "", {"unit_name": p.unit_name, "due": p.unit_due_date})
            if p.unit_due_date and (u["due"] is None or p.unit_due_date < u["due"]):
                u["due"] = p.unit_due_date
        selected = (key or {}).get("unit_no")
        if selected is not None:  # 위 시트에서 고른 호기 → 가운데·아래 시트만
            prows = [p for p in prows if p["unit_no"] == selected]
            return {"head": None, "sheets": {"wbs": self._wbs(s, prows, plans, snap), "plans": self._plans(s, prows, plans, snap)}}
        rows = []
        for u in urows:
            ut = unit_text.get(u["unit_no"], {})
            book = ""
            if u.get("book_status"):
                rev = ""
                try:
                    from ...book.services import book_of_unit

                    b = book_of_unit(u["unit_no"], plant, session=s)
                    rev = f" Rev.{b['cur_rev']}" if b and b.get("cur_rev") is not None else ""
                except Exception:  # noqa: BLE001
                    pass
                book = f"{_sy.code_name(u['book_status'], session=s)}{rev} 막음 {u.get('book_block_cnt') or 0}"
            rows.append({**u, "plant_seq": plant, "base_date": day, "unit_name": ut.get("unit_name"),
                         "wo_text": f"{u['wo_done']}/{u['wo_total']}", "joint_text": f"{u['joint_welded']}/{u['joint_total']}" if u["joint_total"] else "",
                         "judge_text": (f"합격 {u['joint_pass']} · 불합격 {u['joint_fail']} / {u['joint_total']}" if u["joint_total"] else ""),
                         "book_text": book, "due_date": ut.get("due")})
        tot = {"unit_no": f"{len(rows)}개 호기", "wo_text": f"{sum(r['wo_done'] for r in rows)}/{sum(r['wo_total'] for r in rows)}"}
        return {"head": None, "sheets": {"units": {"rows": rows, "total": tot}, "wbs": self._wbs(s, prows, plans, snap),
                                         "plans": self._plans(s, prows, plans, snap)}}

    def _wbs(self, s, prows: list[dict], plans: dict, snap: Snap) -> dict:
        groups: dict[tuple, list[dict]] = {}
        for p in prows:
            k = (p["unit_no"], p.get("wbs_key") or f"-{p['plan_seq']}")
            groups.setdefault(k, []).append(p)
        items = {i.item_seq: i.item_name for i in s.scalars(select(MdItem))}
        rows = []
        for (unit, wk), ps in groups.items():
            first = plans.get(ps[0]["plan_seq"])
            label = (f"{first.wbs_no} {first.wbs_name}".strip() if first and first.wbs_no else (items.get(first.item_seq, "") if first else ""))
            total, done = sum(p["wo_total"] for p in ps), sum(p["wo_done"] for p in ps)
            rows.append({"wbs_key": wk, "unit_no": unit, "wbs_label": label, "plan_cnt": len(ps), "wo_text": f"{done}/{total}",
                         "progress_pct": pct(done, total) or Decimal("0.0")})
        return {"rows": rows}

    def _plans(self, s, prows: list[dict], plans: dict, snap: Snap) -> dict:
        from ...mt.models import MtProdLot
        from ...mt.services import prod_lot_of

        procs = proc_map(s)
        items = {i.item_seq: i.item_name for i in s.scalars(select(MdItem))}
        rows = []
        for p in prows:
            plan = plans.get(p["plan_seq"])
            main, rework = [], []
            for w in wo_siblings(p["plan_seq"], session=s):
                st = snap.states.get(w["wo_seq"])
                if st is None or st[0] == "취소":
                    continue
                pr = procs.get(w["proc_seq"])
                cd = pr.proc_cd if pr else "?"
                (rework if w["orig_wo_seq"] is not None and snap.is_rework(snap.by_seq[w["wo_seq"]]) else main).append(f"{cd} {st[0]}")
            strip = " → ".join(main) + (f" (+R {', '.join(rework)})" if rework else "")
            lot_text, parent = "", ""
            try:
                lot = prod_lot_of(p["plan_seq"], session=s)
                if lot["pending"]:
                    lot_text = f"{lot['lot_no']} (예정)"
                else:
                    row = s.get(MtProdLot, lot["prod_lot_seq"])
                    lot_text = f"{row.lot_no} {_sy.code_name(row.status, session=s)}"
                    if row.used_wo_seq:
                        w = s.get(WoWorkorder, row.used_wo_seq)
                        parent = w.erp_wo_no if w else ""
            except Exception:  # noqa: BLE001
                pass
            rows.append({**{k: v for k, v in p.items() if k != "wo_list"}, "item_name": items.get(plan.item_seq) if plan else None, "routing_text": "", "strip": strip, "lot_text": lot_text,
                         "joint_text": _joint_text(p), "parent_wo": parent})
        return {"rows": rows, "total": {"erp_plan_no": f"{len(rows)}건"}}

    # ---------- Jump (대상 화면의 조회조건 이름. 06-02·06-08·02-05의 조건 이름은 6절 컬럼 이름으로 정했다) ----------
    @staticmethod
    def _unit(rows: list[dict]) -> dict:
        if not rows or not rows[0].get("unit_no"):
            raise Invalid("호기 줄을 고르십시오.")
        return rows[0]

    def jump_to_progress(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._unit(rows)
        return {"program_id": "02-05", "cond": {"plant_seq": r["plant_seq"], "group_by": "호기", "base_date": r.get("base_date")}}

    def jump_to_book(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._unit(rows)
        return {"program_id": "06-08", "cond": {"plant_seq": r["plant_seq"], "pjt_no": r.get("pjt_no"), "unit_no": r["unit_no"]}}

    def jump_to_back(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._unit(rows)
        return {"program_id": "06-02", "cond": {"plant_seq": r["plant_seq"], "target_kind": "호기", "target_key": r["unit_no"]}}

    def jump_to_joints(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._unit(rows)
        return {"program_id": "04-11", "cond": {"plant_seq": r["plant_seq"], "pjt_no": r.get("pjt_no"), "unit_no": r["unit_no"]}}
