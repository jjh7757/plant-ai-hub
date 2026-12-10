"""04 PWHT(ht) 시험이 함께 쓰는 시험 자료 도우미. 시연(`HT-2026-0042`, `202610050021`)과 겹치지 않게 `THT…`·`T-…` 번호를 쓴다.

- `scene(s, ...) -> SimpleNamespace` — 공장 P1의 열처리(P60) 작업지시 + 같은 생산계획의 용접(P50) 작업지시 + PWHT 요구 이음 둘(+ 요구 없는 이음 하나)
  + 유효한 열처리로·기록계(05 계측기). 필요한 키를 담아 돌려준다.
- `make_ht_wo(s, plan, no)` — 같은 생산계획의 P60 작업지시(배분, 열처리로 작업반 `WC160-A`).
- `plan_charge(s, sc, ...)` — `charge_services.charge_save`로 만든 계획 차지.
- `fake_open(monkeypatch, {wo_seq: 실적번호})` — 03 `pp_open_result`가 아직 없어 열린 실적을 흉내 낸다.
- `run_through(s, ch, sc, ...)` — 장입 → 가열 시작 → 출로까지 처리를 부른다(열전대는 미리 붙여 둔다).
- `screen_post(c, program, path, body)`, `user_as(...)` — 화면 호출·로그인 도우미.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.ht import charge_services as cs
from mes.modules.ht.models import HtCharge, HtChargeItem, HtTc
from mes.modules.md.models import MdPlant
from mes.modules.pp import services as pp_services
from mes.modules.wd.models import WdJoint

from ..cl.helpers import make_calib, make_gauge
from ..wd.helpers import make_joint, make_wps
from ..wo.helpers import dispatch, make_plan, make_wo

_n = itertools.count(1)
FOREMAN = "190027"  # 박서준: WC150-A 반장(FOREMAN·WORKER)
OPEN_RESULT = {}  # fake_open이 채운다


def p1(s) -> MdPlant:
    return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()


def attempt(s, fn):
    """실패할 호출을 저장점 안에서 부른다. 오류가 나면 그 호출의 쓰기만 되돌린다(실제 요청은 오류 때 모두 되돌린다)."""
    with s.begin_nested():
        return fn()


def make_ht_wo(s, plan, no: str, *, status: str = "배분"):
    wo = make_wo(s, plan, no, "P60", "접수")
    return dispatch(s, wo, wc_cd="WC160", crew_cd="WC160-A", status=status)


def gauges(s, plant_seq: int, tag: str, *, valid: bool = True) -> tuple[str, str]:
    """열처리로·기록계 계측기 한 쌍. `valid=False`면 교정이 만료된 것."""
    today = clock.today()
    out = []
    for kind, abbr in (("열처리로", "F"), ("온도기록계", "R")):
        no = f"TG-HT-{tag}-{abbr}"
        make_gauge(s, plant_seq, no, kind=kind)
        if valid:
            make_calib(s, no, today - timedelta(days=30), due=today + timedelta(days=300))
        else:
            make_calib(s, no, today - timedelta(days=400), due=today - timedelta(days=30))
        out.append(no)
    return out[0], out[1]


COMBO = dict(pwht_req=True, pwht_temp_min_c=600, pwht_temp_max_c=640, pwht_hold_min=150, pwht_rate_from_c=425, pwht_heat_rate_max=100,
             pwht_cool_rate_max=120, pwht_load_max_c=400)


def scene(s, tag: str = "A", *, combos: list[dict] | None = None, valid: bool = True, joints: int = 2) -> SimpleNamespace:
    """열처리 작업지시 1개 + 용접 작업지시 1개(같은 생산계획) + PWHT 요구 이음 `joints`개 + 요구 없는 이음 1개 + 계측기 한 쌍."""
    plant = p1(s)
    plan = make_plan(s, f"T-PLAN-HT{tag}", plant_seq=plant.plant_seq, pjt_no=f"T-PJT-{tag}", unit_no=f"T-HU-{tag}")
    weld = make_wo(s, plan, f"THTW{tag}01", "P50", "진행")
    ht = make_ht_wo(s, plan, f"THTH{tag}01")
    ws = make_wps(s, f"WPS-THT-{tag}", combos=combos or [COMBO])
    welded = datetime(2027, 1, 15, 10, 0, 0)
    js = [make_joint(s, ws.rev, ws.combos[0], f"THT{tag}-CW-{n:03d}", wo=weld, status="검사대기", pwht_req=True, welded_at=welded)
          for n in range(1, joints + 1)]
    plain = make_joint(s, ws.rev, ws.combos[0], f"THT{tag}-CW-900", wo=weld, status="검사대기", pwht_req=False, welded_at=welded)
    furnace, recorder = gauges(s, plant.plant_seq, tag, valid=valid)
    return SimpleNamespace(plant=plant, plan=plan, weld=weld, ht=ht, wps=ws, joints=js, plain=plain, furnace=furnace, recorder=recorder,
                           plant_seq=plant.plant_seq, tag=tag)


def second_ht_wo(s, sc, no_suffix: str = "02"):
    """같은 생산계획의 두 번째 열처리 작업지시(같은 호기의 다른 장입 품목을 흉내)."""
    return make_ht_wo(s, sc.plan, f"THTH{sc.tag}{no_suffix}")


def plan_charge(s, sc, *, kind: str = "노내전체", wos=None, joints=None, by_user: int | None = 1, plan_at: datetime | None = None,
                tcs: int = 0, **data) -> HtCharge:
    """계획 차지 하나. `wos`는 작업지시 목록(기본 `sc.ht`), 국부면 `joints`(이음번호들)를 행 순서대로 붙인다."""
    wos = wos or [sc.ht]
    items = []
    for n, w in enumerate(wos):
        row = {"_state": "A", "erp_wo_no": w.erp_wo_no, "position": f"대차 {n + 1}"}
        if kind == "국부":
            row["joint_no"] = (joints or [])[n]
        items.append(row)
    tc_rows = [{"_state": "A", "tc_no": f"TC{n}", "channel": f"CH{n}", "location": f"위치 {n}"} for n in range(1, tcs + 1)]
    head = {"plant_seq": sc.plant_seq, "ht_kind": code("4515", kind, session=s), "plan_load_at": plan_at or datetime(2027, 1, 18, 9, 0, 0),
            "furnace_gauge_no": sc.furnace, "recorder_gauge_no": sc.recorder, "procedure_ref": "HT-PROC-1", **data}
    ch, _warn = cs.charge_save(head, items, tc_rows, by_user=by_user, session=s)
    return ch


def fake_open(monkeypatch, mapping: dict[int, int] | None = None, *, paused: bool = False) -> dict:
    """`pp_open_result`가 `wo_seq → result_seq`의 그 실적을 돌려주게 한다(없는 작업지시는 None). 돌려주는 사전을 고치면 이어서 바뀐다."""
    table = dict(mapping or {})

    def _open(wo_seq, worker_seq, term_seq, *, session=None):
        rs = table.get(wo_seq)
        return None if rs is None else {"result_seq": rs, "result_no": f"WRT{rs}", "start_at": clock.now(), "paused": paused}

    monkeypatch.setattr(pp_services, "pp_open_result", _open)
    return table


def load_all(s, ch, *, temp: int = 180, worker: int = 1, now: datetime | None = None):
    now = now or datetime(2027, 1, 18, 9, 30, 0)
    for it in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)):
        cs.charge_load(it.ci_seq, position=it.position or "대차", load_temp_c=temp, worker_seq=worker, term_seq=None, now=now, session=s)


def run_through(s, ch, *, worker: int = 1, load_temp: int = 180, unload_temp: int = 280, t0: datetime | None = None) -> datetime:
    """장입 → 가열 시작 → 출로. 끝 시각을 돌려준다. 열린 실적(`fake_open`)과 열전대 둘 이상이 있어야 한다."""
    t0 = t0 or datetime(2027, 1, 18, 9, 30, 0)
    load_all(s, ch, temp=load_temp, worker=worker, now=t0)
    cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=worker, term_seq=None, now=t0 + timedelta(minutes=5), session=s)
    t1 = t0 + timedelta(hours=20)
    for it in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)):
        cs.charge_unload(it.ci_seq, unload_temp_c=unload_temp, worker_seq=worker, term_seq=None, now=t1, session=s)
    return t1


def chart_file(s, ch, *, now: datetime | None = None):
    """차트 파일 하나를 첨부한다(POP [차트 첨부]와 같은 처리)."""
    import base64

    return cs.charge_attach_files(ch.charge_seq, [{"name": "chart.pdf", "data_b64": base64.b64encode(b"%PDF-1.4 chart").decode()}],
                                  worker_seq=1, term_seq=None, now=now, session=s)


def good_readings(s, ch, *, lo: int = 608, hi: int = 631, hold_h: float = 3, heat: int = 85, cool: int = 95) -> None:
    """합격할 판독값(열전대 전부 같은 값, 유지 시작·끝, 속도). 출로 뒤여야 한다."""
    t = datetime(2027, 1, 18, 15, 20, 0)
    for tc in s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)):
        tc.hold_min_c, tc.hold_max_c = lo, hi
    ch.hold_start_at, ch.hold_end_at = t, t + timedelta(hours=hold_h)
    ch.act_heat_rate_max, ch.act_cool_rate_max = heat, cool
    cs._derive_actuals(ch, list(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq))))
    s.flush()


def ready_for_judge(s, sc, ch, *, by_user: int = 1, **readings) -> None:
    """차지를 출로까지 진행하고 판독을 저장해 `판정대기`로 만든다(열전대 2개 필요 — `plan_charge(tcs=2)`)."""
    run_through(s, ch)
    chart_file(s, ch)
    good_readings(s, ch, **readings)
    cs.charge_chart_commit(ch.charge_seq, by_user=by_user, now=datetime(2027, 1, 19, 10, 10, 0), session=s)


def screen_post(c, program: str, path: str, body: dict | None = None):
    return c.post(f"/api/v1/mes/ht/{program}/{path}", json=body or {}, headers={"X-CSRF-Token": c.headers.get("X-CSRF-Token", "")})


def user_as(make_user, login_as, user_id: str, groups, *, plant: str = "P1", emp_no: str | None = None):
    u = make_user(user_id, groups, plant=plant, emp_no=emp_no)
    c = login_as(user_id)
    c.worker_seq, c.user_seq = u.worker_seq, u.user_seq
    return c


def joints_of(s, sc):
    return [s.get(WdJoint, j.joint_seq) for j in sc.joints]
