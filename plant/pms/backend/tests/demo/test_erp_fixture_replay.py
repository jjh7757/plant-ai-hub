"""시연 seed와 ERP의 실제 송신이 어긋나지 않는다: ERP가 보낸 본문 전부를 한 번 더 받아도 달라지는 것이 없다.

시연 seed는 ERP가 실제로 보낸 본문(`pms/demo_fixture/erp_outbox.json`, ERP 시연 DB의 연동 대기열에서 뽑은 것)을 ERP가 보낸 때에 수신 처리에 넣는다
(`rp/seed/s990_demo_timeline.py`). 그러니 그 본문 전부를 같은 순서로 다시 받아도(ERP가 [전체재전송]을 한 것처럼) 뜻이 있는 차이(행 추가·값 변경)가 없어야 한다.
요청 ID·수신 시각 같은 칸과 연동 기록·알림 같은 기록 표는 받을 때마다 늘거나 바뀌는 것이 당연해서 본다 하지 않는다(`dbsnap.py`).

견본을 다시 뽑는 명령(ERP 시연 seed를 고친 뒤): `plant/docs/시연-자료-대조.md` 4.3절.
"""

from datetime import datetime

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name

from pms import demo
from pms.modules.mf.models import MfDelivItem, MfMat, MfMatDueHist, MfNcr, MfShipment, MfUnit
from pms.modules.pj.models import PjProject
from pms.modules.sy.models import IfLog, SyUser

from .dbsnap import meaningful_diff, snapshot

NO = "HRS-260202-001"
D_NOW = datetime(2026, 12, 18, 14, 0)  # 시연 기준일 D 오후(ERP를 먼저 reset하고 PMS를 나중에 reset해도, 실제 재전송은 D 안에서 일어난다)


def _replay(db, rows):
    out = []
    with clock.freeze(D_NOW), db() as s:
        for r in rows:
            out.append((r, demo.receive(s, r["if_no"], r["payload"], key=r["if_key"])))
        s.commit()
    return out


def _snap(db):
    with db() as s:
        return snapshot(s.connection())


def test_replaying_every_erp_body_changes_nothing(db):
    """ERP 본문 94건을 모두 다시 받는다. 처리하지 못한 줄이 없고(오류 0), 뜻이 있는 차이도 없다."""
    rows = demo.erp_fixture()
    assert len(rows) == 94
    before = _snap(db)
    out = _replay(db, rows)
    bad = [(r["seq"], r["if_no"], o.errors) for r, o in out if [e for e in (o.errors or []) if not isinstance(e, dict) or e.get("level", "error") == "error"]]
    assert bad == []
    diffs = meaningful_diff(before, _snap(db))
    assert diffs == [], "\n".join(diffs[:30])


def test_replaying_twice_still_changes_nothing(db):
    """다시 받은 뒤 한 번 더 받아도 같다(두 번째부터는 기록 표만 늘어난다)."""
    rows = demo.erp_fixture()
    _replay(db, rows)
    mid = _snap(db)
    _replay(db, rows)
    diffs = meaningful_diff(mid, _snap(db))
    assert diffs == [], "\n".join(diffs[:30])


def test_replay_skips_old_material_batches_and_old_quality_bodies(db):
    """연동 계약 6절 "순서": 이미 반영한 배치 번호·통지 순번보다 옛 본문은 건너뛴다. 납품예정일이 되돌아가지 않고, NCR 이슈가 닫혔다 열리지 않는다."""
    from pms.modules.gr.models import IsIssue

    rows = demo.erp_fixture("IF-PMS-08")
    with db() as s:
        due_hist = s.scalar(select(MfMatDueHist.due_hist_seq).order_by(MfMatDueHist.due_hist_seq.desc()).limit(1))
        issue = s.scalars(select(IsIssue).where(IsIssue.issue_no == 4)).one()
        hist_n = _count_issue_hist(s)
    out = _replay(db, rows)
    kinds = {r["seq"]: (r["payload"]["kind"], o.skipped, o.processed) for r, o in out}
    # 마지막 자재 배치(PU20261217-18)와 같은 번호만 처리, 나머지 옛 배치는 모두 건너뜀(16줄)
    assert [k for k, (kind, sk, pr) in kinds.items() if kind == "materials" and sk == 16] == [97, 104, 105, 106]
    assert [k for k, (kind, sk, pr) in kinds.items() if kind == "materials" and pr == 16] == [231]
    with db() as s:
        assert s.scalar(select(MfMatDueHist.due_hist_seq).order_by(MfMatDueHist.due_hist_seq.desc()).limit(1)) == due_hist
        for m in s.scalars(select(MfMat).where(MfMat.item_no.like("PH-HPHDR%"))):
            assert str(m.cur_due_date) == "2026-12-22" and m.last_batch_id == "PU20261217-18"
        assert _count_issue_hist(s) == hist_n
        assert code_name(s.get(IsIssue, issue.issue_seq).status_cd) == "오픈"
        n = s.scalars(select(MfNcr).where(MfNcr.ncr_no == "NCR-2026-0031")).one()
        assert not n.is_gone and n.is_open and n.if_seq_no == 2 and n.rework_wo_no == "202612120001"


def _count_issue_hist(s) -> int:
    from pms.modules.gr.models import IsHist

    return s.scalar(select(func.count()).select_from(IsHist))


def test_demo_state_after_seed_matches_what_erp_sent(db):
    """seed 직후(재전송 전) 값이 ERP가 실제로 보낸 것과 같다: 프로젝트 다섯, 호기별 납품품목(행 번호 2~5), 출하 한 건, 검사 다섯·부적합 하나, 자재 16줄, 외부직원."""
    with db() as s:
        assert {p.erp_pjt_no for p in s.scalars(select(PjProject))} == {NO, "BLR-260701-002", "HRS-261211-001", "HRS-260901-001", "HRS-250502-001"}
        p1 = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == NO)).one()
        items = list(s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == p1.pjt_seq).order_by(MfDelivItem.erp_serl)))
        assert [(i.erp_serl, i.item_no, i.deliv_kind_name, i.is_unit_item, i.is_gone) for i in items] == [(n, NO, "예정일", True, False) for n in (2, 3, 4, 5)]
        units = {u.unit_seq: u for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == p1.pjt_seq))}
        assert [units[i.unit_seq].erp_unit_no for i in items] == [f"{NO}-0{n}" for n in (1, 2, 3, 4)]
        ships = list(s.scalars(select(MfShipment)))
        assert [(x.inv_no, x.deliv_date.isoformat()) for x in ships] == [("202611150001", "2026-11-15")]
        assert code_name(units[items[0].unit_seq].due_judge_cd) == "준수" and units[items[0].unit_seq].ship_status == "Y"
        ext = {u.emp_no: u for u in s.scalars(select(SyUser).where(SyUser.emp_no.like("X%")))}
        assert sorted(ext) == ["X250031", "X260001", "X260012"] and ext["X260001"].partner_name == "한결비파괴검사(주)"
        got = {n: c for n, c in s.execute(select(IfLog.if_no, func.count()).group_by(IfLog.if_no))}
        assert got["IF-PMS-06"] == 53 and got["IF-PMS-08"] == 16  # 53번째는 D(12-18) 09:15 RT 촬영 실적(MES `WR202612180001`)을 받은 ERP의 통지
