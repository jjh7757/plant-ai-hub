"""05 계측기·교정 테스트 도우미. 시연 자료(7.20절)와 겹치지 않게 계측기번호는 `TG-…`, 공장은 시험용 `TP1`을 쓴다."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.cl import calib_services as cs
from mes.modules.cl.models import ClCalib, ClGauge
from mes.modules.ht.models import HtCharge, HtChargeItem
from mes.modules.qi.models import QiInsp, QiInspGauge
from mes.modules.sy import attach_services as att

PDF = b"%PDF-1.4 test"


def make_attach(s, table: str = "cl_calib", *, files: int = 1, grade: str = "사내") -> int:
    """파일이 든 첨부 묶음(화면 틀이 먼저 올려 두는 것과 같다)."""
    group = None
    for i in range(files):
        group, _ = att.attach_put(group, [(f"cert{i}.pdf", PDF + bytes([i]))], grade, "자사", "05", table, None, session=s)
    if not files:
        group = att.attach_new_group("05", table, None, grade, "자사", session=s)
    return group


def make_gauge(s, plant_seq: int, no: str = "TG-001", *, kind: str = "압력계", status: str = "사용", cycle: int | None = None,
               rng=(0, 10), unit: str = "MPa", **more) -> ClGauge:
    g = cs.gauge_register(plant_seq, no, f"시험계측기 {no}", code("5525", kind, session=s), rng[0], rng[1], unit, cycle_months=cycle,
                          session=s, **more)
    if status != "사용":
        g.status = code("5526", status, session=s)
        s.flush()
    return g


def make_calib(s, gauge_no: str, calib_date: date, *, judge: str = "합격", approved: bool = True, due: date | None = None,
               as_found_ok: bool = True, cert_no: str | None = None, points=None, entered_by: int = 1, by: int = 2) -> ClCalib:
    g = cs.gauge_get(gauge_no, session=s)
    data = {"calib_date": calib_date, "due_date": due, "lab_kind": code("5529", "외부", session=s), "lab_name": "시험교정원",
            "cert_no": cert_no or f"CAL-{gauge_no}-{calib_date:%y%m%d}", "as_found_ok": as_found_ok,
            "judge": code("5527", judge, session=s)}
    c = cs.calib_save(g.gauge_seq, None, data, points or [], attach_group_seq=make_attach(s), entered_by=entered_by, session=s)
    if approved:
        cs.calib_approve(c.calib_seq, by=by, session=s)
    return c


def add_use(s, gauge_no: str, d: date, *, form: str = "공정검사", status: str = "확정", wo_seq: int = 9001, n: int = 1,
            unit_no: str | None = "TU-01") -> QiInsp:
    """그 계측기를 쓴 검사 기록(검사 기록이 만들어지는 단계가 아니라 행을 직접 넣는다)."""
    i = QiInsp(insp_no=f"TQ-{d:%y%m%d}-{gauge_no}-{n}", plant_seq=1, insp_date=d, insp_form=code("5512", form, session=s),
               mode=code("5511", "검사원", session=s), stage=code("5510", "해당없음", session=s), wo_seq=wo_seq, plan_seq=9000,
               proc_seq=1, insp_party=code("6032", "자체", session=s), report_no="R", status=code("5509", status, session=s),
               sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s), unit_no=unit_no)
    s.add(i)
    s.flush()
    g = cs.gauge_get(gauge_no, session=s)
    s.add(QiInspGauge(insp_seq=i.insp_seq, gauge_seq=g.gauge_seq, gauge_no=gauge_no, valid_at_use=True, use_role="시험"))
    s.flush()
    return i


def add_charge(s, plant_seq: int, no: str, furnace: str, recorder: str, load: datetime, *, unload: datetime | None = None,
               items: int = 1) -> HtCharge:
    c = HtCharge(charge_no=no, plant_seq=plant_seq, ht_kind=code("4515", "로내", session=s) if _has(s, "4515", "로내") else _first(s, "4515"),
                 status=_first(s, "4514"), furnace_gauge_no=furnace, recorder_gauge_no=recorder, plan_load_at=load, load_start_at=load,
                 unload_end_at=unload, tgt_temp_min_c=600, tgt_temp_max_c=650, tgt_hold_min=60, tc_count=0,
                 sec_grade=code("1511", "사내", session=s))
    s.add(c)
    s.flush()
    for n in range(1, items + 1):
        s.add(HtChargeItem(charge_seq=c.charge_seq, line_no=n, wo_seq=9100 + n, item_seq=1, position="A", pjt_no="TPJ", unit_no="TU-01"))
    s.flush()
    return c


def _first(s, major: str) -> str:
    from mes.modules.sy.models import SyCode

    return s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == major).order_by(SyCode.code_cd)).first()


def _has(s, major: str, name: str) -> bool:
    from mes.modules.sy.models import SyCode

    return s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == major, SyCode.code_name == name)).first() is not None


def actor(make_user, login_as, db, make_plant, uid: str, groups, *, rw=("TP1",), r=()):
    """그룹 권한 + 시험용 공장의 데이터 권한을 가진 사용자와 로그인한 클라이언트. 돌려주는 것: (클라이언트, 사용자)."""
    from ..md.helpers import grant_plants

    u = make_user(uid, list(groups))
    grant_plants(db, u.worker_seq, rw=[make_plant(p) for p in rw], r=[make_plant(p) for p in r])
    return login_as(uid), u


def err_fields(resp) -> set[tuple]:
    """422 응답의 (block, row, field) 집합."""
    return {(e["block"], e["row"], e["field"]) for e in resp.json()["errors"]}


def make_cust(s, cd: str = "TCUST1", name: str | None = None) -> int:
    """시험용 거래처(소속업체·협력사)."""
    from mes.modules.md.models import MdCust

    c = s.scalars(select(MdCust).where(MdCust.cust_cd == cd)).first()
    if c is None:
        c = MdCust(cust_cd=cd, cust_name=name or f"시험거래처 {cd}", biz_reg_no="9999900000", cust_kinds="1101003",
                   trade_status=_first(s, "1104"))
        s.add(c)
        s.flush()
    return c.cust_seq
