"""06 현황 집계 계산 — MES 06 7.17절(현황 계산), 6.7절(집계 테이블), 7.18절 1단계(`RP.DAILY`의 집계).

현황은 실적·검사·부적합·이음의 **원본 기록을 읽어** 만드는 조회다(1.2절). 설비 신호·KPI가 아니다. 이 파일은 읽기만 하고 원본을 고치지 않는다.

## 구조

- `Snap(s, plant_seq, day)`: 한 공장·한 기준일의 원본을 한 번 읽어 두는 묶음. 기준일이 오늘 이후이면 **지금 값**, 지난 날이면
  **그날 끝 시각의 값**으로 되짚는다(작업지시 상태는 02 `wo_status_hist`, 이음 상태는 04 `wd_joint_hist`, 검사 판정은 `judged_at`, 부적합은 발행·종결일).
- `wo_rows`, `crew_rows`, `plan_rows`, `unit_rows`, `qi_view`: 계산만 한다(저장하지 않는다). 06-12~06-14는 오늘이면 이것을 화면을 열 때 부르고,
  지난 날이면 `rp_*_day`를 읽는다(7.17절 표). 두 길이 같은 계산을 쓰므로 오늘의 화면과 그날 밤의 집계가 같은 숫자를 낸다.
- `rp_build(base_date, *, plant_seq=None, session=None)`: 위 계산을 `rp_*_day`에 쓴다. 같은 기준일을 다시 만들면 그날(그 공장)의 행을 지우고 다시 만든다.

## 규칙 요약 (7.17절)

| 값 | 계산 |
|---|---|
| 늦음 | 02 `wo_late_of`(오늘)·같은 표 `late_of`(지난 날, 되짚은 상태로)의 구분·일수 그대로 |
| 작업지시 진행률 | 공정완료·완료 = 100. 용접 공정(`wo.weld_proc_cds`)이 배분·진행이면 용접 ÷ 전체. 비파괴검사 공정(`NDE_PROC_CDS`)이면 판정(요구 상태가 `대기` 아님) ÷ 대상. 그 밖은 비운다(이음 칸이 모두 NULL) |
| 생산계획·호기 진행률 | 완료 작업지시 ÷ 작업지시 × 100. **재작업지시와 취소를 분자·분모에서 뺀다**(02-05와 같다) |
| 이음 진행 | 용접 = 이음 상태가 용접·검사대기·합격·불합격·보수, 판정 = R0 검사 요구가 합격·불합격 |
| 합격률 | `rp.pass_basis` = `첫판정`: 기간 안에 판정된 R0 요구로 이음 하나를 합격·불합격으로(불합격이 하나라도 있으면 불합격). `최종`: 그 이음의 지금(그날) 상태로. 이음 단위 |
| H 대기 | 상태 `배분`, 예정 시작 ≤ 기준일 + 2일, 05 `hold_check`가 대기 |
| 미결 부적합 | 05 `nc_ncr`: 번호가 있고(초안 제외) 종결이 아닌 것 |

원본에 아직 없는 처리(04 `wo_weld_done`, 05 `open_ncr`)는 부르지 않고 같은 기준을 이 파일이 원본 테이블에서 센다(구현 12절).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session

from ..cl import calib_services as _cs
from ..cl.models import ClGauge
from ..md.models import MdCrew, MdPlant
from ..md.services import shift_of
from ..nc.models import NcNcr
from ..pp import result_services as _rs
from ..pp.models import PpResult
from ..pp.services import pp_day_summary
from ..qi.models import QiItpAct, QiNotice, QiReq, QiReqTarget
from ..qi.services import hold_check, trv_get
from ..sy import services as _sy
from ..wd.models import WdJoint, WdJointHist, WdJointNde, WdRepair
from ..wo.models import WoAssign, WoPlan, WoWorkorder
from ..wo.query_services import chunks, late_of, states_on
from ..wo.services import is_weld_wo, wo_late_of
from .models import RpCrewDay, RpPlanDay, RpQiDay, RpUnitDay, RpWoDay

log = logging.getLogger("mes.rp")

NDE_PROC_CDS = ("P70",)  # 비파괴검사 공정(7.17절 "비파괴검사 공정"). 설계서가 코드를 적지 않아 시연 공정표(P70 비파괴검사)로 정했다
WELDED = ("용접", "검사대기", "합격", "불합격", "보수")  # 7.17절 "이음 진행"의 용접
REPAIR_WELDED = ("용접완료", "합격", "불합격")  # 재작업지시의 보수가 용접을 마친 상태(04 7.12절)
OPEN_REQ = ("요청", "접수", "통지중", "검사중")
OPEN_NCR = ("발행", "처리중", "재검사대기")
OPEN_REPAIR = ("대기", "보수중", "용접완료")
PASS_DAYS = 30  # rp_qi_day 합격률 기간(6.7절: 기준일 − 30일 ~ 기준일)
HOLD_LEAD_DAYS = 2  # H 대기 범위: 예정 시작 ≤ 기준일 + 2일(05 QI.DAILY 4와 같다)
Q1 = Decimal("0.1")

TABLES = (("crew", RpCrewDay), ("wo", RpWoDay), ("plan", RpPlanDay), ("unit", RpUnitDay), ("qi", RpQiDay))


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def pct(num: int, den: int) -> Decimal | None:
    """비율(%) 소수 한 자리. 분모 0이면 None."""
    if not den:
        return None
    return (Decimal(num) * 100 / Decimal(den)).quantize(Q1, rounding=ROUND_HALF_UP)


def pass_basis(s: Session) -> str:
    v = (_sy.env("rp.pass_basis", "첫판정", session=s) or "첫판정").strip()
    return v if v in ("첫판정", "최종") else "첫판정"


class _Codes:
    """코드 이름 ↔ 값 메모."""

    def __init__(self, s: Session):
        self.s, self._c, self._n = s, {}, {}

    def cd(self, major: str, name: str) -> str:
        k = (major, name)
        if k not in self._c:
            self._c[k] = _sy.code(major, name, session=self.s)
        return self._c[k]

    def nm(self, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in self._n:
            self._n[value] = _sy.code_name(value, session=self.s)
        return self._n[value]


# ================================================================ 한 공장·한 기준일의 원본 묶음


class Snap:
    """`day`의 끝 시각 기준으로 본 `plant_seq`의 작업지시·이음·검사 요구. 기준일이 오늘 이후면 지금 값이다."""

    def __init__(self, s: Session, plant_seq: int, day: date):
        self.s, self.plant_seq, self.day = s, plant_seq, day
        self.today = clock.today()
        self.live = day >= self.today
        self.end = datetime.combine(day, time(23, 59, 59))
        self.c = _Codes(s)
        self.wos = list(s.scalars(select(WoWorkorder).where(WoWorkorder.plant_seq == plant_seq).order_by(WoWorkorder.wo_seq)))
        self.by_seq = {w.wo_seq: w for w in self.wos}
        self.states = states_on(s, self.wos, day)  # {wo_seq: (상태 이름, 중단)} — 그날 아직 받지 않은 작업지시는 없다
        self.rework_cd = self.c.cd("6011", "재작업")
        self.plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plant_seq == plant_seq))}
        self._joints: list[WdJoint] | None = None

    # ---- 작업지시
    def state(self, w: WoWorkorder) -> str | None:
        st = self.states.get(w.wo_seq)
        return st[0] if st else None

    def stopped(self, w: WoWorkorder) -> bool:
        st = self.states.get(w.wo_seq)
        return bool(st[1]) if st else False

    def is_rework(self, w: WoWorkorder) -> bool:
        return w.work_kind == self.rework_cd

    def counted(self, w: WoWorkorder) -> bool:
        """진척 분자·분모에 드는 작업지시: 받았고, 재작업이 아니고, 취소가 아니다."""
        st = self.state(w)
        return st is not None and st != "취소" and not self.is_rework(w)

    # ---- 이음
    @property
    def joints(self) -> list[WdJoint]:
        if self._joints is None:
            s = self.s
            self._joints = list(s.scalars(select(WdJoint).where(WdJoint.plant_seq == self.plant_seq, WdJoint.is_void == False)  # noqa: E712
                                          .order_by(WdJoint.joint_seq)))
            self._jstate = self._joint_states(self._joints)
            self.joints_by_wo: dict[int, list[WdJoint]] = defaultdict(list)
            self.joints_by_plan: dict[int, list[WdJoint]] = defaultdict(list)
            for j in self._joints:
                self.joints_by_wo[j.wo_seq].append(j)
                w = self.by_seq.get(j.wo_seq)
                if w is not None:
                    self.joints_by_plan[w.plan_seq].append(j)
            seqs = [j.joint_seq for j in self._joints]
            self.nde: dict[int, list[WdJointNde]] = defaultdict(list)  # R0 검사 요구
            self.repairs_by_rework: dict[int, list[WdRepair]] = defaultdict(list)
            canceled = self.c.cd("4510", "취소")
            for part in chunks(seqs):
                for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq.in_(part), WdJointNde.repair_rev == 0)
                                   .order_by(WdJointNde.nde_seq)):
                    self.nde[n.joint_seq].append(n)
                for r in s.scalars(select(WdRepair).where(WdRepair.joint_seq.in_(part), WdRepair.status != canceled)):
                    self.repairs_by_rework[r.rework_wo_seq].append(r)
            self.open_repair_cnt: dict[int, int] = defaultdict(int)
            open_cds = {self.c.cd("4510", n) for n in OPEN_REPAIR}
            for rs in self.repairs_by_rework.values():
                for r in rs:
                    if r.status in open_cds:
                        self.open_repair_cnt[r.joint_seq] += 1
        return self._joints

    def _joint_states(self, joints: list[WdJoint]) -> dict[int, str | None]:
        """이음 상태 이름. 지난 날이면 04 `wd_joint_hist`의 그날 끝 이력으로 되짚는다(이력이 아예 없으면 지금 상태)."""
        cur = {j.joint_seq: self.c.nm(j.status) for j in joints}
        if self.live:
            return cur
        last: dict[int, str] = {}
        has: set[int] = set()
        for part in chunks([j.joint_seq for j in joints]):
            q = (select(WdJointHist).where(WdJointHist.joint_seq.in_(part), WdJointHist.to_status.is_not(None))
                 .order_by(WdJointHist.at, WdJointHist.hist_seq))
            for h in self.s.scalars(q):
                has.add(h.joint_seq)
                if h.at <= self.end:
                    last[h.joint_seq] = h.to_status
        out = {}
        for seq, name in cur.items():
            out[seq] = self.c.nm(last[seq]) if seq in last else ("미착수" if seq in has else name)
        return out

    def jstate(self, j: WdJoint) -> str | None:
        self.joints  # noqa: B018 — 불러 둔다
        return self._jstate.get(j.joint_seq)

    def _rows_asof(self, j: WdJoint) -> list[WdJointNde]:
        self.joints  # noqa: B018
        return [n for n in self.nde.get(j.joint_seq, []) if n.judged_at is None or n.judged_at <= self.end]

    def nde_judged(self, j: WdJoint) -> bool:
        """R0 검사 요구 중 `대기`가 아닌 것이 있다(진행률의 판정, 7.17절)."""
        w = self.c.cd("4509", "대기")
        return any(n.req_status != w for n in self._rows_asof(j))

    def verdict_first(self, j: WdJoint, d_from: date | None = None, d_to: date | None = None) -> str | None:
        """R0 요구의 판정(합격·불합격)으로 본 이음. 불합격이 하나라도 있으면 `fail`. 기간(`d_from`~`d_to`, 기본 기준일)에 판정된 것만."""
        ok, bad = self.c.cd("4509", "합격"), self.c.cd("4509", "불합격")
        rows = [n for n in self._rows_asof(j) if n.req_status in (ok, bad)
                and (d_from is None or n.judged_at is None or n.judged_at.date() >= d_from)
                and (d_to is None or n.judged_at is None or n.judged_at.date() <= d_to)]
        if any(n.req_status == bad for n in rows):
            return "fail"
        return "pass" if rows else None

    def verdict_final(self, j: WdJoint) -> str | None:
        """이음의 지금(그날) 상태로 본 판정: 합격 → pass, 불합격·보수 → fail, 그 밖(검사대기 …)은 센 적 없음."""
        st = self.jstate(j)
        return "pass" if st == "합격" else ("fail" if st in ("불합격", "보수") else None)

    def verdict(self, j: WdJoint, d_from: date | None, basis: str, d_to: date | None = None) -> str | None:
        """합격률에 드는 이음인가(기간 안에 R0 판정이 있어야 한다)와 그 판정."""
        first = self.verdict_first(j, d_from, d_to)
        if first is None:
            return None
        return first if basis == "첫판정" else self.verdict_final(j)

    # ---- 진행
    def weld_counts(self, w: WoWorkorder) -> tuple[int, int]:
        """(용접 끝난 이음 수, 대상 이음 수). 재작업지시는 그 보수 이음, 아니면 그 작업지시의 무효 아닌 이음(04 7.12절과 같은 대상)."""
        self.joints  # noqa: B018
        if self.is_rework(w):
            rs = self.repairs_by_rework.get(w.wo_seq, [])
            ok = {self.c.cd("4510", n) for n in REPAIR_WELDED}
            return sum(1 for r in rs if r.status in ok), len(rs)
        js = self.joints_by_wo.get(w.wo_seq, [])
        return sum(1 for j in js if self.jstate(j) in WELDED), len(js)

    def nde_counts(self, w: WoWorkorder) -> tuple[int, int]:
        """(판정 이음 수, 대상 이음 수): 같은 생산계획의 원 작업지시 이음 중 R0 검사 요구가 있는 것."""
        self.joints  # noqa: B018
        js = [j for j in self.joints_by_plan.get(w.plan_seq, []) if self.nde.get(j.joint_seq)
              and not self.is_rework(self.by_seq[j.wo_seq])]
        return sum(1 for j in js if self.nde_judged(j)), len(js)

    def plan_joint_stats(self, plan_seq: int) -> dict[str, int]:
        self.joints  # noqa: B018
        js = [j for j in self.joints_by_plan.get(plan_seq, []) if not self.is_rework(self.by_seq[j.wo_seq])]
        out = {"joint_total": len(js), "joint_welded": 0, "joint_judged": 0, "joint_pass": 0, "joint_fail": 0}
        for j in js:
            if self.jstate(j) in WELDED:
                out["joint_welded"] += 1
            v = self.verdict_first(j)
            if v:
                out["joint_judged"] += 1
                out["joint_pass" if v == "pass" else "joint_fail"] += 1
        return out


# ================================================================ 작업지시·작업반 (06-12)


def _assign_info(s: Session, wo_seqs: list[int], c: _Codes) -> tuple[dict[int, int], dict[int, str], set[int]]:
    """(해제 아닌 배정 인원 수, 대표 이름, 자격 차단이 있는 작업지시)."""
    from ..md.models import MdWorker

    released = c.cd("2508", "해제")
    blocked_chk, expired = c.cd("2507", "차단"), c.cd("2508", "자격만료")
    cnt: dict[int, int] = defaultdict(int)
    lead: dict[int, str] = {}
    blocked: set[int] = set()
    for part in chunks(wo_seqs):
        rows = list(s.scalars(select(WoAssign).where(WoAssign.wo_seq.in_(part), WoAssign.assign_status != released)
                              .order_by(WoAssign.is_lead.desc(), WoAssign.assign_seq)))
        names = {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(
            MdWorker.worker_seq.in_({a.worker_seq for a in rows})))} if rows else {}
        for a in rows:
            cnt[a.wo_seq] += 1
            lead.setdefault(a.wo_seq, names.get(a.worker_seq, ""))
            if a.check_result == blocked_chk or a.assign_status == expired:
                blocked.add(a.wo_seq)
    return dict(cnt), lead, blocked


def wo_rows(snap: Snap) -> list[dict]:
    """06-12 아래 시트·`rp_wo_day`의 원천. 대상: 그날 끝 상태가 배분·진행·공정완료이거나 그날 완료·공정완료가 된 작업지시.

    돌려주는 dict는 `rp_wo_day` 칸 전부 + 화면용 칸(`erp_wo_no`, `late_name`, `proc_done_at`, `done_at`, `assign_blocked`, `hold_points`, …).
    """
    s, day, c = snap.s, snap.day, snap.c
    pick: list[WoWorkorder] = []
    for w in snap.wos:
        st = snap.state(w)
        if st in ("배분", "진행", "공정완료"):
            pick.append(w)
        elif st == "완료" and any(t is not None and t.date() == day for t in (w.done_at, w.proc_done_at)):
            pick.append(w)
    if not pick:
        return []
    seqs = [w.wo_seq for w in pick]
    cnt, lead, blocked = _assign_info(s, seqs, c)
    # 그날 실적(03): 취소 제외. 열린 작업의 공수는 지금까지(03 `pp_day_summary`와 같은 계산)
    working, canceled = c.cd("3501", "작업중"), c.cd("3501", "취소")
    res: dict[int, list[PpResult]] = defaultdict(list)
    last_at: dict[int, datetime] = {}
    for part in chunks(seqs):
        for r in s.scalars(select(PpResult).where(PpResult.wo_seq.in_(part), PpResult.status != canceled, PpResult.work_date <= day)):
            at = r.end_at or r.start_at
            if r.wo_seq not in last_at or at > last_at[r.wo_seq]:
                last_at[r.wo_seq] = at
            if r.work_date == day:
                res[r.wo_seq].append(r)
    out = []
    for w in pick:
        st = snap.state(w)
        if snap.live:
            lt = wo_late_of(w.wo_seq, snap.day, session=s)
            late_name, late_days = lt["late_name"], lt["days"]
        else:
            late_name, late_days = late_of(st, w.plan_start, w.plan_end, day)
        hold = False
        hold_points: list[dict] = []
        hold_msg = ""
        if st == "배분" and w.plan_start is not None and w.plan_start <= day + timedelta(days=HOLD_LEAD_DAYS):
            hc = hold_check(w.wo_seq, session=s)
            hold = bool(hc["waiting"])
            hold_points, hold_msg = (hc.get("points") or []) if hold else [], (hc.get("message") or "") if hold else ""
        joint_total = joint_welded = nde_target = nde_judged = None
        proc = s.get(_proc_model(), w.proc_seq)
        proc_cd = proc.proc_cd if proc else None
        if is_weld_wo(w, session=s):
            joint_welded, joint_total = snap.weld_counts(w)
        elif proc_cd in NDE_PROC_CDS:
            nde_judged, nde_target = snap.nde_counts(w)
        if st in ("공정완료", "완료"):
            prog = Decimal("100.0")
        elif joint_total:
            prog = pct(joint_welded, joint_total) if st in ("배분", "진행") else Decimal("0.0")
        elif nde_target:
            prog = pct(nde_judged, nde_target)
        else:
            prog = Decimal("0.0")
        rs = res.get(w.wo_seq, [])
        mh = sum((r.labor_hr or Decimal(0) for r in rs if r.status != working), Decimal(0))
        for r in rs:
            if r.status == working:
                mh += _rs.compute(s, r, clock.now(), save=False)["labor_hr"]
        out.append({
            "work_date": day, "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "crew_seq": w.crew_seq, "plan_seq": w.plan_seq,
            "unit_no": w.unit_no or "", "status": st, "stopped": snap.stopped(w), "late_kind": c.cd("2510", late_name),
            "late_days": late_days, "hold_wait": hold, "is_rework": snap.is_rework(w), "joint_total": joint_total,
            "joint_welded": joint_welded, "nde_target": nde_target, "nde_judged": nde_judged, "progress_pct": prog or Decimal("0.0"),
            "result_cnt": len(rs), "work_mh": mh,
            # 화면용(저장하지 않는다)
            "erp_wo_no": w.erp_wo_no, "late_name": late_name, "proc_done_at": w.proc_done_at, "done_at": w.done_at,
            "assign_blocked": w.wo_seq in blocked, "hold_points": hold_points, "hold_message": hold_msg,
            "last_result_at": last_at.get(w.wo_seq), "assign_cnt": cnt.get(w.wo_seq, 0), "assign_lead": lead.get(w.wo_seq, ""),
        })
    return out


def _proc_model():
    from ..md.models import MdProc

    return MdProc


def shift_text(s: Session, crew_seq: int, day: date) -> str:
    """그날 조업(`주간`, `주간·야간`). 01 `shift_of`를 세 시간 간격으로 두드려 그 근무일의 조업을 모은다."""
    kinds: list[str] = []
    for off in range(0, 33, 3):
        r = shift_of(crew_seq, datetime.combine(day, time(0)) + timedelta(hours=off), session=s)
        k = r.get("shift_kind")
        if k and k != "조업외" and r.get("work_date") == day and k not in kinds:
            kinds.append(k)
    return "·".join(sorted(kinds, key=lambda k: 0 if k == "주간" else 1)) or "조업외"


ZERO_COUNTS = {"wo_dispatched": 0, "wo_in_progress": 0, "wo_proc_done_day": 0, "wo_done_day": 0, "late_start": 0, "late_end": 0,
               "stopped": 0, "hold_wait": 0, "assign_blocked": 0}  # 작업지시가 없는 작업반의 값


def crew_counts(rows: list[dict], day: date) -> dict[int, dict]:
    """작업지시 줄들에서 작업반마다 세는 값(배분·진행·공정완료(그날)·완료(그날)·늦음·중단·H 대기·배정 차단)."""
    out: dict[int, dict] = defaultdict(lambda: dict(ZERO_COUNTS))
    for r in rows:
        if r["crew_seq"] is None:
            continue
        o = out[r["crew_seq"]]
        if r["status"] == "배분":
            o["wo_dispatched"] += 1
        elif r["status"] == "진행":
            o["wo_in_progress"] += 1
        pd, dn = r.get("proc_done_at"), r.get("done_at")
        if pd is not None and pd.date() == day:
            o["wo_proc_done_day"] += 1
        if r["status"] == "완료" and dn is not None and dn.date() == day:
            o["wo_done_day"] += 1
        late = r.get("late_name")
        if late == "시작늦음":
            o["late_start"] += 1
        elif late == "종료늦음":
            o["late_end"] += 1
        o["stopped"] += bool(r["stopped"])
        o["hold_wait"] += bool(r["hold_wait"])
        o["assign_blocked"] += bool(r.get("assign_blocked"))
    return out


def crew_rows(snap: Snap, wrows: list[dict] | None = None) -> list[dict]:
    """06-12 위 시트·`rp_crew_day`의 원천: 공장의 사용 중 작업반마다 한 줄."""
    s, day = snap.s, snap.day
    wrows = wo_rows(snap) if wrows is None else wrows
    counts = crew_counts(wrows, day)
    out = []
    for cr in s.scalars(select(MdCrew).where(MdCrew.plant_seq == snap.plant_seq, MdCrew.use_yn == True)  # noqa: E712
                        .order_by(MdCrew.sort_order, MdCrew.crew_seq)):
        sm = pp_day_summary(cr.crew_seq, day, session=s)
        out.append({
            "work_date": day, "crew_seq": cr.crew_seq, "plant_seq": cr.plant_seq, "wc_seq": cr.wc_seq,
            "shift_text": shift_text(s, cr.crew_seq, day), **counts.get(cr.crew_seq, ZERO_COUNTS),
            "result_cnt": sm["result_cnt"], "work_mh": sm["labor_hr"], "stop_min": sm["stop_min"], "open_results": sm["open_cnt"],
            "calls_open": sm["call_open_cnt"], "calls_done": sm["call_done_cnt"], "rebuilt": False,
        })
    return out


# ================================================================ 생산계획·호기 (06-14)


def _ncr_open(snap: Snap, extra=None) -> list[NcNcr]:
    """미결 부적합(05 `open_ncr`와 같은 기준): 번호가 있고(초안 제외) 종결이 아니다. 지난 날이면 발행일 ≤ 기준일이고 그날 이후에 종결된 것도 미결이다."""
    s, c = snap.s, snap.c
    closed = c.cd("6036", "종결")
    q = select(NcNcr).where(NcNcr.plant_seq == snap.plant_seq, NcNcr.ncr_no.is_not(None), NcNcr.issue_date.is_not(None),
                            NcNcr.issue_date <= snap.day)
    out = []
    for n in s.scalars(q.order_by(NcNcr.issue_date, NcNcr.ncr_seq)):
        if n.status == closed and not (not snap.live and n.closed_date is not None and n.closed_date > snap.day):
            continue
        out.append(n)
    return out


def plan_rows(snap: Snap) -> list[dict]:
    """06-14 아래 시트·`rp_plan_day`의 원천: 작업지시가 있는 생산계획마다 한 줄."""
    s, c = snap.s, snap.c
    by_plan: dict[int, list[WoWorkorder]] = defaultdict(list)
    for w in snap.wos:
        if snap.state(w) is not None:
            by_plan[w.plan_seq].append(w)
    ncrs = _ncr_open(snap)
    ncr_by_wo: dict[int, int] = defaultdict(int)
    for n in ncrs:
        ncr_by_wo[n.wo_seq] += 1
    out = []
    for plan_seq, wos in sorted(by_plan.items()):
        p = snap.plans.get(plan_seq)
        if p is None:
            continue
        cw = [w for w in wos if snap.counted(w)]
        done = sum(1 for w in cw if snap.state(w) == "완료")
        rework_all = [w for w in wos if snap.is_rework(w) and snap.state(w) != "취소"]
        trv = None
        try:
            t = trv_get(plan_seq, session=s)
            trv = t["trv_status"] if t else None
        except Exception:  # noqa: BLE001 — 05가 아직 없거나 ITP가 없다
            trv = None
        lot = None
        try:
            from ..mt.services import prod_lot_of

            lot_row = prod_lot_of(plan_seq, session=s)
            if not lot_row["pending"]:
                from ..mt.models import MtProdLot

                lot = s.get(MtProdLot, lot_row["prod_lot_seq"]).status
        except Exception:  # noqa: BLE001
            lot = None
        wo_seqs = {w.wo_seq for w in wos}
        row = {"work_date": snap.day, "plan_seq": plan_seq, "plant_seq": snap.plant_seq, "unit_no": p.unit_no or "",
               "wbs_key": p.wbs_key, "wo_total": len(cw), "wo_done": done, "wo_rework": len(rework_all),
               **snap.plan_joint_stats(plan_seq), "open_ncr": sum(ncr_by_wo.get(q, 0) for q in wo_seqs), "trv_status": trv,
               "prod_lot_status": lot, "progress_pct": pct(done, len(cw)) or Decimal("0.0"),
               # 화면용
               "erp_plan_no": p.erp_plan_no, "pjt_no": p.pjt_no or "", "wo_list": wos}
        out.append(row)
    return out


def unit_rows(snap: Snap, prows: list[dict] | None = None) -> list[dict]:
    """06-14 위 시트·`rp_unit_day`의 원천: 호기마다 한 줄(생산계획 줄을 호기로 묶는다)."""
    prows = plan_rows(snap) if prows is None else prows
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in prows:
        groups[r["unit_no"]].append(r)
    out = []
    for unit_no, rs in sorted(groups.items()):
        wos = [w for r in rs for w in r["wo_list"]]
        cw = [w for w in wos if snap.counted(w)]
        book_status = book_block = None
        try:
            from ..book.services import book_of_unit

            b = book_of_unit(unit_no, snap.plant_seq, session=snap.s)
            if b:
                book_status, book_block = b["status"], b["block_cnt"]
        except Exception:  # noqa: BLE001 — 06 데이터북이 아직 없다
            pass
        done = sum(1 for w in cw if snap.state(w) == "완료")
        row = {"work_date": snap.day, "plant_seq": snap.plant_seq, "unit_no": unit_no, "pjt_no": rs[0]["pjt_no"],
               "plan_cnt": len(rs), "wo_total": len(cw), "wo_done": done,
               "wo_in_progress": sum(1 for w in cw if snap.state(w) == "진행"),
               "wo_dispatched": sum(1 for w in cw if snap.state(w) == "배분"),
               "wo_received": sum(1 for w in cw if snap.state(w) == "접수"),
               "wo_rework": sum(r["wo_rework"] for r in rs),
               **{k: sum(r[k] for r in rs) for k in ("joint_total", "joint_welded", "joint_judged", "joint_pass", "joint_fail", "open_ncr")},
               "book_status": book_status, "book_block_cnt": book_block, "progress_pct": pct(done, len(cw)) or Decimal("0.0")}
        out.append(row)
    return out


# ================================================================ 품질검사 (06-13)


def qi_view(snap: Snap, *, d_from: date | None = None, d_to: date | None = None, filters: dict | None = None) -> dict:
    """06-13의 원천과 `rp_qi_day`의 값. 돌려주는 것: 칸 `counts`(rp_qi_day 칸)와 탭용 목록 `waits`·`holds`·`ncrs`·`rates`·`gauges`.

    `filters`: {pjt_no, unit_no, wc_seq(검사 워크센터 = 요청 작업지시의 배분 워크센터)} — 목록과 합격률에만 건다(counts는 공장 합계).
    """
    s, c, day = snap.s, snap.c, snap.day
    flt = {k: v for k, v in (filters or {}).items() if v}
    d_from = d_from or (day - timedelta(days=PASS_DAYS))
    basis = pass_basis(s)
    items = {}

    def wo_ok(w: WoWorkorder | None) -> bool:
        if w is None:
            return not flt
        return ((not flt.get("pjt_no") or w.pjt_no == flt["pjt_no"]) and (not flt.get("unit_no") or w.unit_no == flt["unit_no"])
                and (not flt.get("wc_seq") or w.disp_wc_seq == flt["wc_seq"]))

    # 검사 요청 대기
    open_req = [c.cd("5506", n) for n in OPEN_REQ]
    reqs = list(s.scalars(select(QiReq).where(QiReq.plant_seq == snap.plant_seq, QiReq.status.in_(open_req),
                                              QiReq.requested_at <= snap.end).order_by(QiReq.requested_at, QiReq.req_seq)))
    # 통지 기한 지남(05 7.18절 2: 접수·통지중·검사중 요청의 통지 중 기록이 없는 것)
    notice_by_req: dict[int, list[QiNotice]] = defaultdict(list)
    overdue = 0
    open_notice_req = {c.cd("5506", n) for n in ("접수", "통지중", "검사중")}
    at = clock.now() if snap.live else snap.end
    for r in reqs:
        for n in s.scalars(select(QiNotice).where(QiNotice.req_seq == r.req_seq).order_by(QiNotice.due_at)):
            notice_by_req[r.req_seq].append(n)
            if (r.status in open_notice_req and n.notice_at is None and n.outcome == c.cd("5508", "대기") and n.due_at < at):
                overdue += 1
    waits = []
    for r in reqs:
        w = snap.by_seq.get(r.wo_seq)
        if not wo_ok(w):
            continue
        act = s.get(QiItpAct, r.act_seq)
        ns = notice_by_req.get(r.req_seq, [])
        first = ns[0] if ns else None
        waits.append({"req_seq": r.req_seq, "req_no": r.req_no, "requested_at": r.requested_at, "wo_seq": r.wo_seq,
                      "erp_wo_no": w.erp_wo_no if w else None, "act_name": act.act_name if act else None,
                      "joint_cnt": s.scalar(select(func.count()).select_from(QiReqTarget).where(QiReqTarget.req_seq == r.req_seq)) or 0,
                      "want_at": r.want_at, "status": r.status, "notice_party": first.insp_party if first else None,
                      "notice_due_at": first.due_at if first else None, "notice_outcome": first.outcome if first else None,
                      "elapsed_hr": round((at - r.requested_at).total_seconds() / 3600, 1)})
    # H 대기(06-12와 같은 범위·같은 판정)
    holds, hold_cnt = [], 0
    for w in snap.wos:
        if snap.state(w) != "배분" or w.plan_start is None or w.plan_start > day + timedelta(days=HOLD_LEAD_DAYS):
            continue
        hc = hold_check(w.wo_seq, session=s)
        if not hc["waiting"]:
            continue
        hold_cnt += 1
        if not wo_ok(w):
            continue
        it = s.get(_item_model(), w.item_seq)
        pts = hc.get("points") or [{}]
        for p in pts:
            holds.append({"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "item_name": it.item_name if it else None,
                          "plan_start": w.plan_start, "act_name": p.get("act_name"), "insp_party": p.get("insp_party"),
                          "point_kind": p.get("point_kind"), "req_no": p.get("req_no"), "message": hc.get("message")})
    # 미결 부적합
    ncrs, n_issue, n_proc, n_retest = [], 0, 0, 0
    for n in _ncr_open(snap):
        name = c.nm(n.status)
        if name == "발행":
            n_issue += 1
        elif name == "재검사대기":
            n_retest += 1
        else:
            n_proc += 1
        w = snap.by_seq.get(n.wo_seq)
        if not (wo_ok(w) and (not flt.get("unit_no") or n.unit_no == flt["unit_no"])):
            continue
        ncrs.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "issue_date": n.issue_date, "status": n.status,
                     "detail_step": n.detail_step, "disp_kind": n.disp_kind, "target_text": n.target_text,
                     "wo_seq": n.wo_seq, "erp_wo_no": w.erp_wo_no if w else None, "days": (day - n.issue_date).days,
                     "pjt_no": n.pjt_no, "unit_no": n.unit_no})
    # 이음 합격률
    snap.joints  # noqa: B018
    judged = ok = bad = 0
    groups: dict[tuple, dict] = {}
    for j in snap.joints:
        v = snap.verdict(j, d_from, basis, d_to)
        if v is None:
            continue
        judged += 1
        ok += v == "pass"
        bad += v == "fail"
        w = snap.by_seq.get(j.wo_seq)
        if not wo_ok(w):
            continue
        rows0 = [n for n in snap._rows_asof(j) if n.req_status in (c.cd("4509", "합격"), c.cd("4509", "불합격"))]
        for method in sorted({n.insp_item_seq for n in rows0}):
            key = (j.pjt_no or "", j.unit_no or "", j.item_seq, method)
            g = groups.setdefault(key, {"pjt_no": key[0], "unit_no": key[1], "item_seq": j.item_seq, "insp_item_seq": method,
                                        "judged": 0, "pass": 0, "fail": 0, "open_repair": 0})
            g["judged"] += 1
            g["pass" if v == "pass" else "fail"] += 1
            g["open_repair"] += snap.open_repair_cnt.get(j.joint_seq, 0)
    rates = []
    for g in groups.values():
        g["pass_rate"] = pct(g["pass"], g["pass"] + g["fail"])
        rates.append(g)
    rates.sort(key=lambda g: (g["pjt_no"], g["unit_no"], g["item_seq"], g["insp_item_seq"]))
    # 계측기(05 `calc_state`로 기준일의 유효상태를 다시 구한다)
    warn = _sy.env_int("cl.warn_days", 30, session=s)
    due = expired = 0
    gauges = []
    for g in s.scalars(select(ClGauge).where(ClGauge.plant_seq == snap.plant_seq).order_by(ClGauge.gauge_no)):
        last = _cs.last_approved(g.gauge_seq, s, upto=day)
        state = _cs.calc_state(last, day, warn, s)
        if state == "유효":
            continue
        due += state == "만료임박"
        expired += state in ("만료", "미교정")
        gauges.append({"gauge_seq": g.gauge_seq, "gauge_no": g.gauge_no, "gauge_name": g.gauge_name, "wc_seq": g.wc_seq,
                       "due_date": last.due_date if last else None, "valid_state": c.cd("5528", state)})
    counts = {"work_date": day, "plant_seq": snap.plant_seq, "req_waiting": len(reqs), "notice_overdue": overdue,
              "hold_wait_wo": hold_cnt, "ncr_issued": n_issue, "ncr_in_process": n_proc, "ncr_retest": n_retest,
              "joints_judged": judged, "joints_pass": ok, "joints_fail": bad, "pass_rate": pct(ok, ok + bad),
              "gauges_due": due, "gauges_expired": expired}
    return {"counts": counts, "waits": waits, "holds": holds, "ncrs": ncrs, "rates": rates, "gauges": gauges, "basis": basis}


def _item_model():
    from ..md.models import MdItem

    return MdItem


# ================================================================ 집계 쓰기 (7.18절 1단계)


def _cols(model) -> list[str]:
    skip = {"created_by", "created_at", "updated_by", "updated_at"}
    return [col.name for col in model.__table__.columns if col.name not in skip]


def _write(s: Session, model, rows: list[dict], *, rebuilt: bool, at: datetime) -> int:
    cols = _cols(model)
    for r in rows:
        vals = {k: r.get(k) for k in cols if k in r}
        vals["built_at"] = at
        if "rebuilt" in cols:
            vals["rebuilt"] = rebuilt
        s.add(model(**vals))
    s.flush()
    return len(rows)


def rp_build(base_date: date, *, plant_seq: int | None = None, session: Session | None = None, rebuilt: bool = False) -> dict:
    """`base_date`(기준일) 끝 시각의 값으로 `rp_crew_day`·`rp_wo_day`·`rp_plan_day`·`rp_unit_day`·`rp_qi_day`를 지우고 다시 만든다(7.18절 1단계).

    `plant_seq`를 주면 그 공장만, 없으면 모든 공장. `rebuilt`가 참이면 만든 행에 `다시 집계` 표시(`rp_crew_day.rebuilt`, 06-15 [다시 집계]).
    커밋하지 않는다(부른 쪽의 트랜잭션). 표 하나의 계산이 실패하면 그 표만 건너뛰고(세이브포인트로 되돌림) 나머지는 만든다.

    돌려주는 것: `{"rows": {"crew": n, "wo": n, "plan": n, "unit": n, "qi": n}, "errors": [(표, 메시지)], "plants": [plant_seq…]}`.
    """
    s = _s(session)
    now = clock.now().replace(microsecond=0)
    plants = [plant_seq] if plant_seq is not None else list(s.scalars(select(MdPlant.plant_seq).order_by(MdPlant.plant_seq)))
    rows = dict.fromkeys(("crew", "wo", "plan", "unit", "qi"), 0)
    errors: list[tuple[str, str]] = []
    for p in plants:
        snap = Snap(s, p, base_date)
        cache: dict[str, Any] = {}

        def wrows():
            return cache.setdefault("wo", wo_rows(snap))

        def prow():
            return cache.setdefault("plan", plan_rows(snap))

        makers = {"crew": lambda: crew_rows(snap, wrows()), "wo": wrows, "plan": prow, "unit": lambda: unit_rows(snap, prow()),
                  "qi": lambda: [qi_view(snap)["counts"]]}
        for key, model in TABLES:
            try:
                with s.begin_nested():
                    data = makers[key]()
                    s.execute(delete(model).where(model.work_date == base_date, model.plant_seq == p))
                    rows[key] += _write(s, model, data, rebuilt=rebuilt, at=now)
            except Exception as e:  # noqa: BLE001 — 그 표만 실패
                log.warning("RP 집계 실패 %s 공장 %s: %s", model.__tablename__, p, e, exc_info=True)
                errors.append((model.__tablename__, f"{type(e).__name__}: {e}"[:300]))
    return {"rows": rows, "errors": errors, "plants": plants}
