"""시연 seed 2단계 — 05 부적합 `NCR-2026-0031`(05 7.20절): D 시점 처리중·보수대기, 이력의 시각과 사람, 재작업지시 202612120001 연결, 보수 R1, 미결 집계, ERP 송신함."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.ifm.models import IfOutbox
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcNcr, NcNcrHist
from mes.modules.wd.models import WdJoint, WdRepair
from mes.modules.wo.models import WoWorkorder


def _ncr(s):
    return s.scalars(select(NcNcr).where(NcNcr.ncr_no == "NCR-2026-0031")).one()


def test_ncr_state_at_d(demo):  # 05 7.20: 처리중 / 보수대기, 처리유형 보수 R1, 발견 검사 QI-2026-00118, 발행 2026-12-11
    with demo() as s:
        n = _ncr(s)
        assert (code_name(n.status, session=s), code_name(n.detail_step, session=s)) == ("처리중", "보수대기")
        assert code_name(n.disp_kind, session=s) == "보수" and n.repair_rev == 1 and str(n.issue_date) == "2026-12-11"
        assert n.target_text.endswith("HPEV-CW-017") and n.content.startswith("RT 결과 루트부 3시 방향 융합불량 6mm")
        w = {x.wo_seq: x.erp_wo_no for x in s.scalars(select(WoWorkorder))}
        assert w[n.wo_seq] == "202611160003" and w[n.found_wo_seq] == "202611160004" and w[n.rework_wo_seq] == "202612120001"


def test_ncr_history_times(demo):  # 05 7.20 표: 11:19 발행, 12-12 10:40 결정, 10:45 회부, 14:08 동의, 15:02 재작업지시연결
    with demo() as s:
        n = _ncr(s)
        h = [(code_name(x.event, session=s), str(x.at)[:16]) for x in s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq))]
        got = dict(h)
        assert got["발행"] == "2026-12-11 11:19" and got["결정"] == "2026-12-12 10:40" and got["회부"] == "2026-12-12 10:45"
        assert got["동의"] == "2026-12-12 14:08" and got["재작업지시연결"] == "2026-12-12 15:02"


def test_rework_order_and_repair(demo):  # 02·04: 재작업지시 202612120001 배분(WC150-A, 12-21~22 주간), 04 보수 R1 `대기`, 이음 017 불합격
    with demo() as s:
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == "202612120001")).one()
        assert code_name(w.status, session=s) == "배분" and str(w.plan_start) == "2026-12-21" and str(w.plan_end) == "2026-12-22" and w.ncr_seq
        rep = s.scalars(select(WdRepair)).one()
        assert rep.repair_rev == 1 and rep.ncr_no == "NCR-2026-0031" and code_name(rep.status, session=s) == "대기"
        assert code_name(s.get(WdJoint, rep.joint_seq).status, session=s) == "불합격"


def test_open_ncr_counts_it(demo):  # 미결 부적합: 2호기 1건, 1호기 0건
    with demo() as s:
        rows = nc.open_ncr({"unit_no": "HRS-260202-001-02"}, session=s)
        assert [r["ncr_no"] for r in rows] == ["NCR-2026-0031"]
        assert nc.open_ncr({"unit_no": "HRS-260202-001-01"}, session=s) == []


def test_outbox_sequences(demo):  # IF-MES-07: NCR-2026-0031 순번 1(11:19)·2(12-12 14:08), 모두 성공
    with demo() as s:
        rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-07", IfOutbox.if_key == "NCR-2026-0031").order_by(IfOutbox.seq_no)))
        assert [r.seq_no for r in rows] == [1, 2] and all(code_name(r.state, session=s) == "성공" for r in rows)
