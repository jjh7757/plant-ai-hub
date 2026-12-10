"""06 추적(`tr`) 시험 도우미: 진짜 원천 행(출고 → 식별표 → 절단 → 피스 → 투입 → 이음·패스 → 검사 → 부적합)으로 한 장면을 만든다.

시연 번호(`6A2107K`·`HPEV-CW-017` 등)와 겹치지 않게 `T-TR…` 번호를 쓴다. 시각은 `conftest`가 2027-01-19 10:00으로 고정한다(`NOW`).

`scene(s, "A")` → `SimpleNamespace(plant, plan, unit_no, pjt_no, wo, issue, tag, pieces[3], cut, inp, wps, joints[], welder, wcons, consumable_tag, insp, ...)`:
- 호기 `T-TR-A-02`(끝 두 자리 02 → "[2호기]"), 프로젝트 `T-TR-PJT-A`, 생산계획 `T-TRP-A`, 용접 작업지시 `TTRA0001`
- 용해번호 `T-HEAT-A`, LotNo `T-LOT-A`, 식별표 `MI…`(`tag_no`), 피스 `-01`·`-02`(투입), `-03`(잔재, 사용가능)
- 이음 `T-TRA-CW-001`·`-002`(모재 A = 피스 `-02`, B = 피스 `-01`), 용접사 스탬프 `W-TR{tag}`, 패스 1~2, 용접재료 식별표(제조 Lot `T-MFR-{tag}`)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.md.models import MdItem, MdPlant, MdWorker
from mes.modules.mt.models import MtCut, MtIdtag, MtInput, MtIssue, MtPiece, MtProdLot
from mes.modules.qi.models import QiNdeJoint
from mes.modules.tr import index_services as ix

from ..qi.helpers import make_insp
from ..rp.helpers import ncr as make_ncr
from ..wd.helpers import make_joint, make_pass, make_welder, make_wps
from ..wo.helpers import make_plan, make_wo

NOW = datetime(2027, 1, 19, 10, 0, 0)
TUBE, CONS = "RM-TB-213T22-3840", "CM-ER70S2-24"


def item_of(s, item_no: str) -> MdItem:
    return s.scalars(select(MdItem).where(MdItem.item_no == item_no)).one()


def plant_seq(s) -> int:
    """시연 공장 P1(`biz_unit_cd`). 없으면 첫 공장."""
    return s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).first() or s.scalars(select(MdPlant.plant_seq).order_by(MdPlant.plant_seq)).first()


def worker_seq(s, emp_no: str = "190027") -> int:
    return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp_no)).one()


def make_issue(s, plant: int, out_no: str, lot_no: str, heat_no: str | None, item_no: str = TUBE, *, qty: str = "480", unit: str = "M",
               unit_no: str | None = None, pjt_no: str | None = None, wo_seq: int | None = None) -> MtIssue:
    it = item_of(s, item_no)
    i = MtIssue(plant_seq=plant, erp_out_no=out_no, erp_out_serl=1, out_kind=code("3510", "출고", session=s), seq_no=1, out_date=date(2027, 1, 18),
                item_seq=it.item_seq, lot_no=lot_no, heat_no=heat_no, mill_cert_no=f"MTC-{lot_no}", qty=Decimal(qty), unit_cd=unit, out_wh_cd="T-WH",
                sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s), file_count=0,
                recv_kind=code("3518", "원자재", session=s), recv_status=code("3509", "수령", session=s), first_recv_at=NOW, last_recv_at=NOW,
                if_request_id="TEST", pjt_no=pjt_no, unit_no=unit_no, wo_seq=wo_seq)
    s.add(i)
    s.flush()
    return i


def make_tag(s, issue: MtIssue, tag_no: str, *, qty: str = "480", remain: str = "468", status: str = "대조완료", **kw) -> MtIdtag:
    v = dict(tag_no=tag_no, plant_seq=issue.plant_seq, issue_seq=issue.issue_seq, item_seq=issue.item_seq, lot_no=issue.lot_no, heat_no=issue.heat_no or "",
             mill_cert_no=issue.mill_cert_no, qty=Decimal(qty), unit_cd=issue.unit_cd, used_qty=Decimal(qty) - Decimal(remain), remain_qty=Decimal(remain),
             status=code("3511", status, session=s), issued_by=1, issued_at=NOW, sec_grade=code("1511", "사내", session=s),
             data_origin=code("1512", "자사", session=s), location="잔재 랙 R-2", pjt_no=issue.pjt_no, unit_no=issue.unit_no)
    v.update(kw)
    t = MtIdtag(**v)
    s.add(t)
    s.flush()
    return t


def make_cut(s, tag: MtIdtag, wo, **kw) -> MtCut:
    v = dict(plant_seq=tag.plant_seq, src_kind="식별표", tag_seq=tag.tag_seq, consumed_qty=Decimal("6"), result_seq=0, wo_seq=wo.wo_seq, crew_seq=0,
             term_seq=0, cut_by=1, cut_at=NOW)
    v.update(kw)
    c = MtCut(**v)
    s.add(c)
    s.flush()
    return c


def make_piece(s, tag: MtIdtag, cut: MtCut, suffix: str, *, parent: MtPiece | None = None, status: str = "사용가능", unit_no: str | None = None,
               pjt_no: str | None = None, qty: str = "3") -> MtPiece:
    p = MtPiece(piece_no=f"{tag.tag_no}-{suffix}", plant_seq=tag.plant_seq, tag_seq=tag.tag_seq, cut_seq=cut.cut_seq,
                parent_piece_seq=parent.piece_seq if parent else None, item_seq=tag.item_seq, lot_no=tag.lot_no, heat_no=tag.heat_no, qty=Decimal(qty),
                unit_cd=tag.unit_cd, length_mm=3000, status=code("3514", status, session=s), transfer_method=code("3513", "각인", session=s), transfer_mark="시험", transfer_by=1, transfer_at=NOW, unit_no=unit_no, pjt_no=pjt_no)
    s.add(p)
    s.flush()
    return p


def make_input(s, wo, *, piece: MtPiece | None = None, tag: MtIdtag | None = None, prod_lot: MtProdLot | None = None, status: str = "투입",
               issue: MtIssue | None = None, qty: str = "3") -> MtInput:
    kind = "피스" if piece else ("식별표" if tag else "생산Lot")
    src_tag = tag or (s.get(MtIdtag, piece.tag_seq) if piece else None)
    i = MtInput(plant_seq=wo.plant_seq, result_seq=0, wo_seq=wo.wo_seq, input_kind=code("3515", kind, session=s), tag_seq=tag.tag_seq if tag else None,
                piece_seq=piece.piece_seq if piece else None, prod_lot_seq=prod_lot.prod_lot_seq if prod_lot else None,
                issue_seq=(issue.issue_seq if issue else (src_tag.issue_seq if src_tag else 0)), item_seq=(src_tag.item_seq if src_tag else wo.item_seq),
                lot_no=(src_tag.lot_no if src_tag else "-"), heat_no=(src_tag.heat_no if src_tag else None), qty=Decimal(qty),
                unit_cd="M", status=code("3516", status, session=s), input_by=1, input_at=NOW, pjt_no=wo.pjt_no, unit_no=wo.unit_no)
    s.add(i)
    s.flush()
    return i


def make_prod_lot(s, plan, lot_no: str | None = None, status: str = "생산중") -> MtProdLot:
    lot = MtProdLot(lot_no=lot_no or f"{plan.erp_plan_no}-01", plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq, qty=Decimal("2"),
                    is_default=True, status=code("3517", status, session=s))
    s.add(lot)
    s.flush()
    return lot


def scene(s, tag: str = "A", *, n_joints: int = 2, passes: bool = True, emp_no: str | None = None, plant: int | None = None) -> SimpleNamespace:
    """위 머리말의 장면. 호출한 세션 안에서 만들고 flush만 한다. 용접사는 장면마다 다른 사람이어야 한다(`A` = 박서준, 그 밖 = 송지호)."""
    plant = plant or plant_seq(s)
    unit_no, pjt_no = f"T-TR-{tag}-02", f"T-TR-PJT-{tag}"
    plan = make_plan(s, f"T-TRP-{tag}", plant_seq=plant, pjt_no=pjt_no, unit_no=unit_no, unit_name=f"시험호기 {tag}", pjt_name=f"시험프로젝트 {tag}",
                     item_seq=item_of(s, TUBE).item_seq)
    wo = make_wo(s, plan, f"TTR{tag}0001", "P50", "진행")
    issue = make_issue(s, plant, f"TTRO{tag}1", f"T-LOT-{tag}", f"T-HEAT-{tag}", unit_no=unit_no, pjt_no=pjt_no)
    tg = make_tag(s, issue, f"MI20270119{ord(tag[0]):04d}")
    cut = make_cut(s, tg, wo)
    p1, p2, p3 = (make_piece(s, tg, cut, f"0{n}", status=st, unit_no=unit_no, pjt_no=pjt_no)
                  for n, st in ((1, "투입"), (2, "투입"), (3, "사용가능")))
    inputs = [make_input(s, wo, piece=p1), make_input(s, wo, piece=p2)]
    wps = make_wps(s, f"WPS-T-TR-{tag}", rev_no="2")
    welder = make_welder(s, worker_seq(s, emp_no or ("190027" if tag == "A" else "X250031")), f"W-TR{tag}")
    cons_issue = make_issue(s, plant, f"TTRC{tag}1", f"T-CLOT-{tag}", f"T-MFR-{tag}", item_no=CONS, qty="5", unit="KG", unit_no=unit_no, pjt_no=pjt_no)
    ctag = make_tag(s, cons_issue, f"MI20270119{ord(tag[0]) + 500:04d}", qty="5", remain="4")
    joints = []
    for n in range(1, n_joints + 1):
        j = make_joint(s, wps.rev, wps.combos[0], f"T-TR{tag}-CW-{n:03d}", wo=wo, status="검사대기", base_a_kind=code("3515", "피스", session=s),
                       base_a_seq=p2.piece_seq, base_a_no=p2.piece_no, base_a_heat=tg.heat_no, base_b_kind=code("3515", "피스", session=s),
                       base_b_seq=p1.piece_seq, base_b_no=p1.piece_no, base_b_heat=tg.heat_no, welded_at=NOW)
        if passes:
            make_pass(s, j, pass_no=1, welder_seq=welder.welder_seq, tag_seq=ctag.tag_seq, start_at=datetime(2027, 1, 5, 9, 0) + timedelta(minutes=n))
            make_pass(s, j, pass_no=2, welder_seq=welder.welder_seq, tag_seq=ctag.tag_seq, start_at=datetime(2027, 1, 5, 9, 0) + timedelta(minutes=100 + n))
        joints.append(j)
    insp = make_insp(s, wo, no=f"T-QI-TR-{tag}", party="자체", items=("RT",))
    for j in joints:
        s.add(QiNdeJoint(insp_seq=insp.insp_seq, joint_seq=j.joint_seq, repair_rev=0, joint_no=j.joint_no, stage=code("4508", "용접뒤", session=s),
                         judge=code("5514", "합격", session=s)))
    s.flush()
    return SimpleNamespace(plant=plant, plan=plan, unit_no=unit_no, pjt_no=pjt_no, wo=wo, issue=issue, tag=tg, cut=cut, pieces=[p1, p2, p3],
                           inputs=inputs, wps=wps, joints=joints, welder=welder, cons_issue=cons_issue, cons_tag=ctag, insp=insp,
                           heat=f"T-HEAT-{tag}", lot=f"T-LOT-{tag}", mfr=f"T-MFR-{tag}")


def add_ncr(s, sc, no: str = "T-NCR-TR-1", *, status: str = "발행", joint=None):
    """부적합 한 건(`nc_ncr` + 이음 대상)."""
    from mes.modules.nc.models import NcNcrTarget

    n = make_ncr(s, sc.plan, sc.wo, no, status=status)
    j = joint or sc.joints[0]
    s.add(NcNcrTarget(ncr_seq=n.ncr_seq, serl=1, target_kind=code("5516", "이음", session=s), joint_seq=j.joint_seq, target_no=j.joint_no, defect_rev=0,
                      qty=Decimal("1")))
    s.flush()
    return n


def build_index(s) -> dict:
    """원본 전체를 색인한다(시험에서 증분을 처음부터 끝까지)."""
    return ix.sync_drain(s)


def add_charge(s, sc, no: str = "T-HT-TR-1", *, joints=None, judge: str | None = "합격", whole_wo: bool = False):
    """PWHT 차지 한 건. `joints`의 이음은 `pwht_charge_seq`를 이 차지로 둔다(PWHT 반영). `whole_wo`면 이음 행 없이 작업지시 전체 장입 줄만 넣는다."""
    from mes.modules.ht.models import HtCharge, HtChargeItem
    from mes.modules.sy.models import SyCode

    first = lambda major: s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == major).order_by(SyCode.code_cd)).first()  # noqa: E731
    c = HtCharge(charge_no=no, plant_seq=sc.plant, ht_kind=first("4515"), status=first("4514"), furnace_gauge_no="T-HTF", recorder_gauge_no="T-REC",
                 plan_load_at=NOW, load_start_at=NOW, tgt_temp_min_c=600, tgt_temp_max_c=650, tgt_hold_min=60, tc_count=0,
                 judge=code("6034", judge, session=s) if judge else None, judged_at=NOW if judge else None, sec_grade=code("1511", "사내", session=s))
    s.add(c)
    s.flush()
    if whole_wo:
        s.add(HtChargeItem(charge_seq=c.charge_seq, line_no=1, wo_seq=sc.wo.wo_seq, item_seq=sc.wo.item_seq, position="A", pjt_no=sc.pjt_no,
                           unit_no=sc.unit_no, loaded_at=NOW))
    for j in joints or []:
        j.pwht_charge_seq, j.pwht_done_at = c.charge_seq, NOW
    s.flush()
    return c
