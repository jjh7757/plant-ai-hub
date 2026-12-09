"""04 용접관리 시험이 함께 쓰는 시험 자료 도우미. 시연 자료(`WPS-GT-012`·`WPS-GS-021` 등)와 겹치지 않게 `…-T…` 번호를 쓴다.

- `make_pqr(s, pqr_no="PQR-T001", *, status="승인", …) -> WdPqr` — 인증된(`승인`) PQR 한 건(파일 포함).
- `make_wps(s, wps_no="WPS-T001", *, rev_no="1", status="유효", …) -> SimpleNamespace(wps, rev, combos, layers, pqr)` —
  WPS 한 개정(층·조합 포함). `status="유효"`면 `current_rev_seq`까지 맞춘다.
- `make_joint(s, rev, combo, joint_no, *, wo=None, jt_abbr="CW", status="미착수", **kw) -> WdJoint` — 일람표가 있는 이음 한 건
  (작업지시·계획·일람표를 필요하면 같이 만든다). 같은 `wo`를 넘기면 같은 일람표에 이음이 쌓인다.
- `make_pass(s, joint, *, repair_rev=0, status="완료", **kw) -> WdWeldPass` — 그 이음·차수의 용접 기록(없으면 만듦)과 패스 한 건.
"""

from __future__ import annotations

import zlib
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.sy import attach_services as att
from mes.modules.wd.models import (
    WdJoint, WdJointType, WdPqr, WdWeld, WdWeldPass, WdWeldmap, WdWps, WdWpsCombo, WdWpsLayer, WdWpsRev,
)

from ..md.docs_util import pdf
from ..wo.helpers import make_plan, make_wo

NOW = datetime(2027, 1, 18, 9, 0, 0)
COMBO_DEFAULT = dict(p_no_a="1", p_no_b="1", thk_min_mm=Decimal("3"), thk_max_mm=Decimal("25"), od_min_mm=None, filler_spec="SFA-5.18",
                     filler_class="ER70S-2", f_no="6", a_no="1", preheat_min_c=10, interpass_max_c=250, pwht_req=False)


def make_pqr(s, pqr_no: str = "PQR-T001", *, status: str = "승인", processes: str = "GTAW", p_no_a: str = "1", p_no_b: str = "1",
             thk_mm: str | Decimal = "10", grade: str = "대외비", created_by: int | None = None, with_file: bool = True,
             **kw) -> WdPqr:
    values = dict(pqr_no=pqr_no, test_date=date(2026, 6, 1), processes=processes, base_spec_a="SA-516 Gr.70", base_spec_b="SA-516 Gr.70",
                  p_no_a=p_no_a, p_no_b=p_no_b, thk_mm=Decimal(str(thk_mm)), filler_class="ER70S-2", f_no="6", a_no="1",
                  test_summary="인장·굽힘 합격", status=code("1510", status, session=s), attach_group_seq=0,
                  sec_grade=code("1511", grade, session=s), data_origin=code("1512", "자사", session=s))
    if status in ("승인", "폐지"):
        values.update(certified_by=created_by or 0, certified_at=NOW)
    values.update(kw)
    r = WdPqr(**values)
    s.add(r)
    s.flush()
    if created_by is not None:
        r.created_by = created_by
    r.attach_group_seq = att.attach_new_group("04", "wd_pqr", r.pqr_seq, grade, "자사", session=s)
    if with_file:
        att.attach_put(r.attach_group_seq, [("pqr.pdf", pdf())], grade, "자사", "04", "wd_pqr", r.pqr_seq, session=s)
    s.flush()
    return r


def make_wps(s, wps_no: str = "WPS-T001", *, rev_no: str = "1", status: str = "유효", processes: tuple[str, ...] = ("GTAW",),
             positions: str = "1G,2G,5G,6G", combos: list[dict] | None = None, layers: list[tuple] | None = None, pqr: WdPqr | None = None,
             grade: str = "사내", written_by: int = 0, effective_date: date | None = None, purge_required: bool = False,
             with_file: bool = True, wps: WdWps | None = None, title: str = "시험 WPS") -> SimpleNamespace:
    """`layers`는 `(층구분, 프로세스[, 재료 분류])` 목록(기본: 첫 프로세스로 루트·필러·캡). `combos`는 `COMBO_DEFAULT`에 덮어쓸 값의 목록(기본 한 줄)."""
    if wps is None:
        wps = WdWps(wps_no=wps_no, title=title, use_yn=True, remark="")
        s.add(wps)
        s.flush()
    pqr = pqr or make_pqr(s, f"PQR-{wps.wps_no}-{rev_no}")
    rev = WdWpsRev(wps_seq=wps.wps_seq, rev_no=rev_no, status=code("1510", status, session=s), effective_date=effective_date or date(2026, 7, 1),
                   processes="+".join(processes), joint_design="V형 개선 60°, 루트 간격 2mm", positions=positions, purge_required=purge_required,
                   written_by=written_by, written_at=NOW, attach_group_seq=0, sec_grade=code("1511", grade, session=s),
                   data_origin=code("1512", "자사", session=s))
    if status == "유효":
        rev.approved_by, rev.approved_at = written_by + 1, NOW
    s.add(rev)
    s.flush()
    rev.attach_group_seq = att.attach_new_group("04", "wd_wps_rev", rev.wps_rev_seq, grade, "자사", session=s)
    if with_file:
        att.attach_put(rev.attach_group_seq, [("wps.pdf", pdf())], grade, "자사", "04", "wd_wps_rev", rev.wps_rev_seq, session=s)
    out_layers = []
    for n, lay in enumerate(layers or [(k, processes[0]) for k in ("루트", "필러", "캡")], start=1):
        w = WdWpsLayer(wps_rev_seq=rev.wps_rev_seq, sort_no=n, layer_kind=code("4505", lay[0], session=s),
                       process=code("4501", lay[1], session=s), filler_class=lay[2] if len(lay) > 2 else None, filler_dia_text="2.4",
                       current_range="80~130A", voltage_range="10~14V", polarity="DCEN")
        s.add(w)
        out_layers.append(w)
    out_combos = []
    for n, c in enumerate(combos or [{}], start=1):
        w = WdWpsCombo(wps_rev_seq=rev.wps_rev_seq, combo_no=n, pqr_seq=pqr.pqr_seq, **{**COMBO_DEFAULT, **c})
        s.add(w)
        out_combos.append(w)
    s.flush()
    if status == "유효":
        wps.current_rev_seq = rev.wps_rev_seq
    s.flush()
    return SimpleNamespace(wps=wps, rev=rev, combos=out_combos, layers=out_layers, pqr=pqr)


def make_joint(s, rev: WdWpsRev, combo: WdWpsCombo | None, joint_no: str, *, wo=None, jt_abbr: str = "CW", status: str = "미착수",
               **kw) -> WdJoint:
    if wo is None:
        plan = make_plan(s, f"T-PLAN-{joint_no}")
        wo = make_wo(s, plan, f"TWJ{zlib.crc32(joint_no.encode()) % 10**8:08d}", "P50")
    jt = s.scalars(select(WdJointType).where(WdJointType.jt_abbr == jt_abbr)).one()
    wm = s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == wo.wo_seq)).first()
    if wm is None:
        wm = WdWeldmap(plant_seq=wo.plant_seq, wo_seq=wo.wo_seq, item_seq=wo.item_seq, drawing_no="T-DWG", dwg_rev_no="0",
                       status=code("4520", "확정", session=s), joint_cnt=0, pjt_no=wo.pjt_no or "T-PJT", unit_no=wo.unit_no or "T-U1",
                       sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s))
        s.add(wm)
        s.flush()
    values = dict(joint_no=joint_no, plant_seq=wo.plant_seq, map_seq=wm.map_seq, item_seq=wo.item_seq, wo_seq=wo.wo_seq, jt_seq=jt.jt_seq,
                  location="시험 위치", weld_position="5G", thk_mm=Decimal("10"), base_a_p_no="1", base_b_p_no="1",
                  wps_rev_seq=rev.wps_rev_seq, combo_seq=combo.combo_seq if combo else None,
                  status=code("4504", status, session=s), repair_rev=0, is_void=False, pjt_no=wo.pjt_no, unit_no=wo.unit_no,
                  sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s))
    values.update(kw)
    j = WdJoint(**values)
    s.add(j)
    s.flush()
    return j


def make_pass(s, joint: WdJoint, *, repair_rev: int = 0, status: str = "완료", **kw) -> WdWeldPass:
    w = s.scalars(select(WdWeld).where(WdWeld.joint_seq == joint.joint_seq, WdWeld.repair_rev == repair_rev)).first()
    if w is None:
        w = WdWeld(joint_seq=joint.joint_seq, repair_rev=repair_rev, wo_seq=joint.wo_seq, status=code("4522", "진행", session=s), started_at=NOW,
                   stamp_marked=False)
        s.add(w)
        s.flush()
    values = dict(weld_seq=w.weld_seq, pass_no=1, layer_kind=code("4505", "루트", session=s), welder_seq=1, process=code("4501", "GTAW", session=s),
                  wps_rev_seq=joint.wps_rev_seq, combo_seq=joint.combo_seq or 0, layer_seq=0, position="5G", result_seq=0, start_at=NOW,
                  status=code("4523", status, session=s), qual_state_at_save=code("4503", "유효", session=s), wpq_seq=0, recorded_by=1)
    values.update(kw)
    p = WdWeldPass(**values)
    s.add(p)
    s.flush()
    return p


def make_tag(s, item_seq: int, tag_no: str, *, heat_no: str = "T-HEAT-1"):
    """모재로 쓸 자재식별표(03 `mt_idtag`) 한 건. 이음의 `base_a_kind`는 `식별표`, `base_a_seq`는 이 행의 `tag_seq`."""
    from mes.modules.mt.models import MtIdtag

    t = MtIdtag(tag_no=tag_no, plant_seq=1, issue_seq=0, item_seq=item_seq, lot_no="T-LOT-1", heat_no=heat_no, qty=Decimal("1"), unit_cd="EA",
                remain_qty=Decimal("1"), status=code("3511", "발행", session=s), issued_by=0, issued_at=NOW,
                sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s))
    s.add(t)
    s.flush()
    return t


# ---------------------------------------------------------------- 용접사·자격·연속성 (2026-12-09 추가, 04-04~04-06·welder_check 시험용)


def make_welder(s, worker_seq: int, stamp: str, *, status: str = "사용"):
    """용접사 한 명(스탬프)."""
    from mes.modules.sy.services import system_user
    from mes.modules.wd.models import WdWelder

    w = WdWelder(worker_seq=worker_seq, stamp_no=stamp, status=code("4517", status, session=s), registered_at=date(2026, 1, 1),
                 stamp_assigned_by=system_user("SYSTEM", session=s))
    s.add(w)
    s.flush()
    return w


def add_wpq(s, welder, process: str = "GTAW", test_date: date = date(2026, 1, 10), *, wpq_no: str | None = None, status: str = "유효",
            rng_f: str = "6", rng_pos: str = "1G,2G,5G,6G", thk_max: str | None = "8.0", od_min: str | None = "25", refresh: bool = True, **kw):
    """WPQ 한 건을 직접 넣는다(합격이면 `자격시험` 연속성 줄도). `status`가 `불합격`이면 결과도 불합격."""
    from mes.modules.sy.services import system_user
    from mes.modules.wd import qual_services as qs
    from mes.modules.wd.models import WdWelderLog, WdWpq

    ok = status != "불합격"
    values = dict(wpq_no=wpq_no or f"WQ-{welder.stamp_no}-{process[:2]}-{test_date:%y%m%d}", welder_seq=welder.welder_seq,
                  process=code("4501", process, session=s), test_kind=code("4518", "최초", session=s), test_date=test_date,
                  cp_p_no="1", cp_thk_mm=Decimal("4.0"), cp_od_mm=Decimal("38.1"), cp_position="6G", cp_f_no="6", cp_backing="없음",
                  test_method="굽힘", result=code("6034", "합격" if ok else "불합격", session=s), witness="시험 감독",
                  rng_thk_max_mm=Decimal(thk_max) if thk_max else None, rng_od_min_mm=Decimal(od_min) if od_min else None,
                  rng_positions=rng_pos, rng_f_nos=rng_f, status=code("4519", status, session=s), attach_group_seq=0,
                  sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s))
    values.update(kw)
    p = WdWpq(**values)
    s.add(p)
    s.flush()
    if ok:
        s.add(WdWelderLog(welder_seq=welder.welder_seq, process=p.process, used_date=test_date, src_kind=code("4506", "자격시험", session=s),
                          pass_count=0, wpq_seq=p.wpq_seq, approval=code("4507", "승인", session=s),
                          entered_by=system_user("SYSTEM", session=s), entered_at=NOW, is_corrected=False))
        s.flush()
    if refresh:
        qs.qual_refresh(welder.welder_seq, process, today=test_date, session=s)
    return p


def add_log(s, welder, process: str, used: date, *, src: str = "용접기록", approval: str = "승인", entered_by: int | None = None, **kw):
    """연속성 기록 한 줄을 직접 넣는다."""
    from mes.modules.sy.services import system_user
    from mes.modules.wd.models import WdWelderLog

    values = dict(welder_seq=welder.welder_seq, process=code("4501", process, session=s), used_date=used, src_kind=code("4506", src, session=s),
                  pass_count=1 if src == "용접기록" else 0, approval=code("4507", approval, session=s),
                  entered_by=entered_by or system_user("SYSTEM", session=s), entered_at=NOW, is_corrected=False)
    values.update(kw)
    lg = WdWelderLog(**values)
    s.add(lg)
    s.flush()
    return lg


def qual_file(s, name: str = "wpq.pdf") -> int:
    """파일이 든 첨부 묶음(WPQ 양식·증빙 필요한 처리용). 묶음 키."""
    return att.attach_put(None, [(name, pdf())], "사내", "자사", "04", None, None, session=s)[0]


# ---------------------------------------------------------------- 이음 일람표 (04-10·04-11·04-18, 2026-12-09 추가)


def make_drawing(s, drawing_no: str, rev_no: str = "A"):
    """01 도면 하나와 유효 Rev(일람표의 도면번호·Rev 검사용). `MdDrawing`을 돌려준다."""
    from mes.modules.md.models import MdDrawing, MdDrawingRev

    d = s.scalars(select(MdDrawing).where(MdDrawing.drawing_no == drawing_no)).first()
    if d is None:
        d = MdDrawing(drawing_no=drawing_no, title=f"시험 도면 {drawing_no}", use_yn=True)
        s.add(d)
        s.flush()
    g = att.attach_new_group("01", "md_drawing_rev", 0, "사내", "자사", session=s)
    r = MdDrawingRev(dwg_seq=d.dwg_seq, rev_no=rev_no, status=code("1510", "유효", session=s), effective_from=date(2026, 1, 1),
                     sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s), attach_group_seq=g, registered_by=0)
    s.add(r)
    s.flush()
    d.current_rev_seq = r.dwg_rev_seq
    s.flush()
    return d


def make_item(s, item_no: str, abbr: str, material: str = "", drawing_no: str | None = None):
    """일람표 시험용 품목(약호·재질 지정). 시연 품목과 겹치지 않게 `T…` 번호."""
    from mes.modules.md.models import MdItem
    from mes.modules.sy.services import code_list

    it = MdItem(item_no=item_no, item_name=f"시험 품목 {item_no}", spec="", asset_name="반제품", base_unit_cd="EA", base_unit_name="EA",
                proc_type=code_list("1107", session=s)[0]["code"], is_lot=False, material=material, drawing_no=drawing_no,
                item_status=code_list("1105", session=s)[0]["code"], sec_grade=code("1511", "사내", session=s),
                data_origin=code("1512", "자사", session=s), item_abbr=abbr, erp_changed_at=datetime(2026, 1, 1), if_request_id="TEST",
                erp_deleted=False)
    s.add(it)
    s.flush()
    return it


def make_piece(s, item_seq: int, piece_no: str, *, plant_seq: int, heat_no: str = "T-HEAT-P1"):
    """모재로 쓸 피스(03 `mt_piece`) 한 건."""
    from mes.modules.mt.models import MtPiece

    t = make_tag(s, item_seq, f"TMI-{piece_no}", heat_no=heat_no)
    t.plant_seq = plant_seq
    p = MtPiece(piece_no=piece_no, plant_seq=plant_seq, tag_seq=t.tag_seq, cut_seq=0, item_seq=item_seq, lot_no="T-LOT-1", heat_no=heat_no,
                qty=Decimal("1"), unit_cd="EA", status=_first_code("3514", s), transfer_method=_first_code("3513", s), transfer_mark="시험",
                transfer_by=0, transfer_at=NOW)
    s.add(p)
    s.flush()
    return p


def _first_code(major: str, s) -> str:
    from mes.modules.sy.services import code_list

    return code_list(major, session=s)[0]["code"]


def make_weld_scene(s, tag: str = "A", *, abbr: str | None = None, material: str = "", plan_status: str = "접수", wps_combos: list[dict] | None = None,
                    positions: str = "1G,2G,5G,6G"):
    """일람표 시험 한 장면: 품목(약호 `TW{tag}`)·도면·생산계획·용접(P50) 작업지시·유효 WPS(조합 기본 P1-P1, 두께 3~25).
    `SimpleNamespace(item, wo, plan, wps(make_wps의 반환), plant_seq, drawing_no)`."""
    from mes.modules.md.models import MdPlant

    drawing_no = f"T-WMD-{tag}"
    make_drawing(s, drawing_no)
    it = make_item(s, f"T-WM-{tag}", abbr or f"TW{tag}", material, drawing_no)
    plan = make_plan(s, f"T-PLAN-WM{tag}", item_seq=it.item_seq, drawing_no=drawing_no, pjt_no=f"T-PJT-{tag}", unit_no=f"T-U-{tag}")
    wo = make_wo(s, plan, f"TWM{tag}0000001", "P50", plan_status)
    wps = make_wps(s, f"WPS-TWM-{tag}", combos=wps_combos, positions=positions)
    plant = s.scalars(select(MdPlant).where(MdPlant.plant_seq == wo.plant_seq)).one()
    return SimpleNamespace(item=it, wo=wo, plan=plan, wps=wps, plant_seq=plant.plant_seq, drawing_no=drawing_no)


# ---------------------------------------------------------------- POP 용접 기록 (P04-01~05, 2026-12-09 추가)

WELD_LAYERS = [("가용접", "GTAW", "ER70S-2"), ("루트", "GTAW", "ER70S-2"), ("필러", "GTAW", "ER70S-2"), ("캡", "GTAW", "ER70S-2")]


def weld_scene(db, pop_worker, tag: str, *, n_joints: int = 2, emp: str | None = None, stamp: str | None = None, wpq_date: date = date(2026, 12, 1),
               purge: bool = False, issue: bool = True, layers=None, wps_status: str = "유효", combos: list[dict] | None = None,
               material: str = "SA-516 Gr.70", thk: str = "4.0"):
    """POP 용접 기록 시험 한 장면(시각은 부른 쪽이 2027-01-19로 고정한다).

    용접사(작업반 `WC150-A` 명단, GTAW WPQ) · 유효 WPS(층 가용접·루트·필러·캡 ER70S-2, 조합 P1-P1 3~25mm, 예열 ≥10 · 층간 ≤250) ·
    배분된 P50 작업지시 · 확정 일람표와 이음 `n_joints`개(모재 A·B 피스, 재질 `material`) · 불출(ER70S-2, 건조 불필요).
    `SimpleNamespace(wo, plan, joints[joint_seq], joint_nos[], worker, welder_seq, wps, issue_seq, cons_tag, pieces[(a, b)], item_seq, plant_seq, crew)`."""
    from mes.modules.wd import cons_services as cs

    from . import cons_helpers as ch
    from ..pp.helpers import crew_seq, setup_wo

    emp = emp or f"TWP{tag}"[:20]
    worker = pop_worker(emp, groups=("WORKER",), name=f"용접{tag}")
    wo_seq, plan_seq = setup_wo(db, f"TWP{tag}0001", plan_no=f"TWP-PL-{tag}")
    with db() as s:
        from mes.modules.wo.models import WoPlan, WoWorkorder

        wo = s.get(WoWorkorder, wo_seq)
        it = make_item(s, f"T-WP-{tag}", f"TWP{tag}"[:10], material)
        welder = make_welder(s, worker, stamp or f"W-P{tag}"[:10])
        add_wpq(s, welder, "GTAW", wpq_date, wpq_no=f"WQ-P{tag}-GT")
        w = make_wps(s, f"WPS-TWP-{tag}", layers=layers or WELD_LAYERS, purge_required=purge, status=wps_status, combos=combos)
        joints, nos, pieces = [], [], []
        for n in range(1, n_joints + 1):
            base_no = f"MI{zlib.crc32(tag.encode()) % 10**8:08d}{n:04d}"
            pa = make_piece(s, it.item_seq, base_no + "-01", plant_seq=wo.plant_seq)
            pb = make_piece(s, it.item_seq, base_no + "-02", plant_seq=wo.plant_seq)
            j = make_joint(s, w.rev, w.combos[0], f"TWP{tag}-CW-{n:03d}", wo=wo, thk_mm=Decimal(thk), od_mm=Decimal("38.1"),
                           base_a_p_no=None, base_b_p_no=None)
            _add_nde(s, j)
            joints.append(j.joint_seq)
            nos.append(j.joint_no)
            pieces.append((pa.piece_seq, pb.piece_seq))
        cons_item = "CM-ER70S2-24"
        from mes.modules.md.models import MdItem
        from mes.modules.wd.models import WdConsumable

        cons_item_seq = s.scalars(select(MdItem.item_seq).where(MdItem.item_no == cons_item)).one()
        if s.scalars(select(WdConsumable).where(WdConsumable.item_seq == cons_item_seq)).first() is None:
            ch.make_cons(s, cons_item, dry_required=False, exposure_hours=None)
        ct = ch.make_tag(s, cons_item, qty="5", pjt=wo.pjt_no, unit=wo.unit_no, plant_seq=wo.plant_seq)
        iss = cs.cons_issue(ct.tag_seq, worker, wo_seq, "2", by_worker=worker, session=s).issue_seq if issue else None
        return SimpleNamespace(wo=wo_seq, plan=plan_seq, joints=joints, joint_nos=nos, worker=worker, welder_seq=welder.welder_seq, wps=w.rev.wps_rev_seq,
                               combo=w.combos[0].combo_seq, issue_seq=iss, cons_tag=ct.tag_seq, cons_tag_no=ct.tag_no, pieces=pieces,
                               item_seq=it.item_seq, plant_seq=wo.plant_seq, crew=crew_seq(db), emp=emp, map_seq=s.get(WdJoint, joints[0]).map_seq)


def _add_nde(s, j, method: str = "RT", stage: str = "용접뒤", rev: int = 0, status: str = "대기"):
    from mes.modules.md.models import MdInspItem
    from mes.modules.wd.models import WdJointNde

    it = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == method)).one()
    n = WdJointNde(joint_seq=j.joint_seq, repair_rev=rev, insp_item_seq=it.insp_item_seq, extent_pct=Decimal("100"),
                   stage=code("4508", stage, session=s), req_status=code("4509", status, session=s), is_extra=False, src_note="일람표")
    s.add(n)
    s.flush()
    return n


def insp_item_seq(s, cd: str = "RT") -> int:
    from mes.modules.md.models import MdInspItem

    return s.scalars(select(MdInspItem.insp_item_seq).where(MdInspItem.insp_item_cd == cd)).one()


def start_weld_result(db, sc, *, workers=None, h: int = 8, m: int = 0, wo_seq: int | None = None) -> int:
    """`sc.wo`(또는 `wo_seq`)의 실적을 2027-01-19 h:m에 시작한다(용접사 = `sc.worker`, 역할 `용접사`). 실적 키."""
    from ..pp.helpers import at, freeze, start

    freeze(at(h, m))
    ws_ = workers if workers is not None else [{"worker_seq": sc.worker, "role": "용접사"}]
    return start(db, wo_seq or sc.wo, ws_[0]["worker_seq"], workers=ws_)["result_seq"]


def actor(sc, worker: int | None = None, *, term: int | None = None):
    from mes.modules.wd.weld_services import Actor

    return Actor(worker_seq=worker or sc.worker, term_seq=term, crew_seq=sc.crew, plant_seq=sc.plant_seq)


def fake_inputs(monkeypatch, *, reject: str | None = None) -> list:
    """03 `mt_input_add`를 가짜로: 부른 (result_seq, src, qty)를 모은다. `reject`면 그 코드로 `MtReject`."""
    from mes.modules.mt import services as mt_s

    calls: list = []

    def fake(result_seq, src, qty, ctx, *, session=None):
        if reject:
            raise mt_s.MtReject(reject, "출고되지 않은 자재입니다.")
        calls.append((result_seq, src, qty))
        return 900000 + len(calls)

    monkeypatch.setattr(mt_s, "mt_input_add", fake)
    return calls


def fitup_body(sc, i: int = 0, **kw) -> dict:
    """합격 취부 한 번의 본문(모재 A·B = 장면의 피스, 투입 확인)."""
    a, b = sc.pieces[i]
    body = {"wo_seq": sc.wo, "joint_seq": sc.joints[i], "gap_mm": "2.5", "hilo_mm": "0.3", "bevel_deg": "37.5", "clean_ok": True,
            "purge_ok": True, "judge": "합격", "base_a": {"kind": "피스", "seq": a}, "base_b": {"kind": "피스", "seq": b}, "confirm_input": True}
    body.update(kw)
    return body


def pass_body(sc, i: int = 0, layer: str = "루트", **kw) -> dict:
    body = {"wo_seq": sc.wo, "joint_seq": sc.joints[i], "layer_kind": layer, "cons_issue_seq": sc.issue_seq, "position": "5G"}
    if layer in ("가용접", "루트"):
        body["preheat_c"] = 18
    else:
        body["interpass_c"] = 140
    body.update(kw)
    return body


import pytest  # noqa: E402


@pytest.fixture()
def weld_env(monkeypatch, db):
    """POP 용접 기록 시험의 바탕: 05 `hold_check`를 대기 없음으로(시험 작업지시에는 ITP가 없다), POP 무입력 로그아웃을 늘림,
    시각 2027-01-19 08:00. 시험 모듈에서 `from .helpers import weld_env`로 가져와 쓴다."""
    from mes.modules.qi import services as qi_s

    from ..pp.helpers import D0, freeze, long_idle

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})
    long_idle(db)
    freeze(D0)
    return True
