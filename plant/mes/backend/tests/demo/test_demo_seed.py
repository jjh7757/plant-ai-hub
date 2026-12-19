"""시연 거래 자료 seed 1단계(02 작업지시 · 03 실적·자재 · 04 용접, 검사 전까지)가 설계서(개요 10절)의 번호·상태·수를 그대로 만드는가.

seed를 두 번 돌려도 안전한지는 보지 않는다(`uv run mes reset` 전용).
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select

from plant_common.codes import code_name

from mes.modules.ifm.models import IfOutbox
from mes.modules.md.models import MdItem
from mes.modules.mt.models import MtIdtag, MtPiece
from mes.modules.pp.models import PpResult
from mes.modules.wd.models import WdJoint, WdWeldPass, WdWelderLog
from mes.modules.wd.models import WdQualState
from mes.modules.wo.models import WoPlan, WoRecvLog, WoWorkorder


def _status(s, wo_no):
    return code_name(s.scalar(select(WoWorkorder.status).where(WoWorkorder.erp_wo_no == wo_no)), session=s)


def test_plans_and_work_orders(demo):  # 개요 10.2 번호
    with demo() as s:
        plans = set(s.scalars(select(WoPlan.erp_plan_no)))
        assert {"202611150001", "202611150002", "202611150003", "202612060001"} <= plans
        got = {w: _status(s, w) for w in ("202611160001", "202611160002", "202611160003", "202611160004", "202611160005",
                                          "202612070001", "202612070002", "202612120001")}
        assert got == {"202611160001": "완료", "202611160002": "완료", "202611160003": "완료", "202611160004": "진행",
                       "202611160005": "배분", "202612070001": "배분", "202612070002": "접수", "202612120001": "배분"}
        # 수신 기록: 0001·0003의 완료 통지(순번 2)가 반영됨
        n = s.scalar(select(func.count()).select_from(WoRecvLog).where(WoRecvLog.erp_wo_no.in_(["202611160001", "202611160003"]),
                                                                           WoRecvLog.seq_no == 2))
        assert n == 2


def test_results_numbers(demo):  # 03 7.22 실적번호
    with demo() as s:
        nos = set(s.scalars(select(PpResult.result_no)))
        assert {"WR202611300001", "WR202612050003", "WR202612140002", "WR202612140005", "WR202612160003", "WR202612160007"} <= nos
        last = s.scalars(select(PpResult).where(PpResult.result_no == "WR202612160007")).one()
        assert last.is_proc_done and str(last.start_at) == "2026-12-16 13:00:00" and str(last.end_at) == "2026-12-16 17:20:00"
        assert float(last.labor_hr) == 8.33333 and last.worker_cnt == 2
        assert float(s.scalars(select(PpResult).where(PpResult.result_no == "WR202612140005")).one().labor_hr) == 6.0
        # 열린 실적이 남아 있지 않다(시연 기준일에 POP에서 바로 시작해 볼 수 있다)
        assert s.scalar(select(func.count()).select_from(PpResult).where(PpResult.status == "3501001")) == 0


def test_results_stop_and_foreman_confirm(demo):  # 03 7.22 "0003의 실적" 표: 12-14 정지 30분, 12-16 오전 실적, 반장 확인
    import json

    from mes.modules.md.models import MdWorker
    from mes.modules.pp.models import PpStop

    with demo() as s:
        by_no = {r.result_no: r for r in s.scalars(select(PpResult).where(PpResult.result_no.like("WR2026121%")))}
        r = by_no["WR202612140002"]
        # 08:05 ~ 12:00(235분)에서 크레인·운반 대기 09:40 ~ 10:10을 뺀다(7.4절: 작업시간 = 전체 - 휴게 - 정지)
        assert (r.stop_min, r.work_min, float(r.labor_hr)) == (30, 205, 3.41667)
        st = s.scalars(select(PpStop).where(PpStop.result_seq == r.result_seq)).one()
        assert (str(st.from_at), str(st.to_at), st.stop_min, st.end_kind) == ("2026-12-14 09:40:00", "2026-12-14 10:10:00", 30, "해제")
        assert code_name(st.stop_reason, session=s) == "크레인·운반 대기"
        # ERP로 나간 값도 정지를 뺀 값이다(IF-MES-03 작업시간·공수, IF-MES-04 사람별 공수)
        sent = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-03", IfOutbox.if_key == "WR202612140002")).one().payload)
        assert (sent["work_min"], sent["labor_hr"]) == (205, "3.41667")
        labor = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-04", IfOutbox.if_key == "WR202612140002|190027")).one().payload)
        assert (labor["work_min"], labor["labor_hr"]) == (205, "3.41667")
        am = by_no["WR202612160003"]
        assert str(am.end_at) == "2026-12-16 12:00:00" and (am.work_min, float(am.labor_hr)) == (238, 3.96667)
        # 반장 확인: 12-14의 두 실적은 17:10, 12-16의 두 실적은 17:35에 박서준
        foreman = s.scalar(select(MdWorker.worker_seq).where(MdWorker.emp_no == "190027"))
        for no, when in (("WR202612140002", "2026-12-14 17:10:00"), ("WR202612140005", "2026-12-14 17:10:00"),
                         ("WR202612160003", "2026-12-16 17:35:00"), ("WR202612160007", "2026-12-16 17:35:00")):
            assert (by_no[no].confirmed_by, str(by_no[no].confirmed_at)) == (foreman, when), no


def test_tags_and_pieces(demo):  # 03 7.22 식별표·피스
    with demo() as s:
        tags = {t.tag_no: t for t in s.scalars(select(MtIdtag))}
        assert {"MI202611170004", "MI202611170005", "MI202611180002", "MI202611180003", "MI202612150002"} <= set(tags)
        a1 = tags["MI202611180003"]
        assert a1.heat_no == "6A2107K" and a1.lot_no == "HB2611-A1-0457" and float(a1.remain_qty) == 468
        assert code_name(a1.status, session=s) == "대조완료"
        pcs = {p.piece_no: p for p in s.scalars(select(MtPiece))}
        assert {"MI202611180003-01", "MI202611180003-02", "MI202611180003-03"} <= set(pcs)
        assert code_name(pcs["MI202611180003-03"].status, session=s) == "사용가능"


def test_joints(demo):  # 개요 10.3, 04 7.18: 이음 번호·상태
    with demo() as s:
        rows = list(s.execute(select(WdJoint.joint_no, WdJoint.status)))
        by_prefix = Counter()
        for no, st in rows:
            by_prefix[(no.rsplit("-", 1)[0], code_name(st, session=s))] += 1
        # 2단계(05 검사): 증발기 1차 RT 001~030 중 29 합격·017 불합격(보수 대기), 031~060 검사대기. 과열기 48 모두 합격
        assert by_prefix[("HPEV-CW", "합격")] == 29 and by_prefix[("HPEV-CW", "불합격")] == 1 and by_prefix[("HPEV-CW", "검사대기")] == 30
        assert by_prefix[("HPSH-CW", "합격")] == 48
        assert by_prefix[("HPSH3-CW", "미착수")] == 48
        assert sum(v for (p, _), v in by_prefix.items() if p.startswith("HPHD")) == 14  # 2호기 0005의 10개 + 1호기 보강 노즐 4개(2026-12-11)
        u1 = list(s.execute(select(WdJoint.joint_no, WdJoint.status).join(WoWorkorder, WoWorkorder.wo_seq == WdJoint.wo_seq)
                            .where(WoWorkorder.erp_wo_no == "202610240001").order_by(WdJoint.joint_no)))
        assert [no for no, _ in u1] == [f"HPHD-NZ-00{n}" for n in (5, 6, 7, 8)]  # 이음번호 채번은 품목 약어·유형별 순번(2호기 0005가 001~004)
        assert {code_name(st, session=s) for _no, st in u1} == {"검사대기"}  # 용접·육안 합격, PT(NZ 유형의 비파괴) 기록은 없다
        nos = {no for no, _ in rows}
        assert "HPEV-CW-001" in nos and "HPEV-CW-060" in nos and "HPHD-EP-001" in nos and "HPHD-NZ-004" in nos and "HPHD-FL-002" in nos
        # HPEV-CW-017: 박서준 W-07, 모재 A = -02 · B = -01
        j = s.scalars(select(WdJoint).where(WdJoint.joint_no == "HPEV-CW-017")).one()
        assert j.base_a_no == "MI202611180003-02" and j.base_b_no == "MI202611180003-01"
        passes = s.scalar(select(func.count()).select_from(WdWeldPass))
        assert passes >= 3 * 108


def test_welder_quals(demo):  # 04 7.18 자격 상태(시연 기준일 기준 판정)
    with demo() as s:
        from mes.modules.wd.models import WdWelder

        stamp = {w.welder_seq: w.stamp_no for w in s.scalars(select(WdWelder))}
        st = {(stamp[r.welder_seq], code_name(r.process, session=s)): (code_name(r.qual_state, session=s), str(r.expire_date))
              for r in s.scalars(select(WdQualState))}
        assert st[("W-19", "GTAW")] == ("만료", "2026-12-08")
        assert st[("W-07", "GTAW")] == ("유효", "2027-06-16")
        assert st[("W-03", "GTAW")][0] == "유효" and st[("W-11", "SMAW")][0] == "유효"


def test_outbox_all_sent(demo):  # 시연 자료가 만든 송신 대기 행은 이미 보낸 것으로 닫혀 있다
    with demo() as s:
        pending = s.scalar(select(func.count()).select_from(IfOutbox).where(
            IfOutbox.direction == "1517001", IfOutbox.state.in_(["1516001", "1516004"])))
        assert pending == 0
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.if_no.in_(["IF-MES-03", "IF-MES-04"]))) > 0


def test_consumable_available(demo):  # 03 7.22: D 기준 MI202611170005 불출 가능 3.4 KG
    with demo() as s:
        from mes.modules.wd import cons_services as cs

        t = s.scalars(select(MtIdtag).where(MtIdtag.tag_no == "MI202611170005")).one()
        assert float(cs.cons_available(t.tag_seq, session=s)["qty"]) == 3.4


def test_no_demo_without_flag(app, db):  # 기본 `run_all(s)`(= `mes reset --no-demo`)에는 거래 자료가 없다
    with db() as s:
        assert s.scalar(select(func.count()).select_from(WoWorkorder)) == 0
        assert s.scalar(select(func.count()).select_from(PpResult)) == 0
        assert s.scalar(select(func.count()).select_from(WdJoint)) == 0
        assert s.scalar(select(func.count()).select_from(MtIdtag)) == 0


def test_shared_demo_values_match_other_systems(demo):  # 시연-자료-대조 3.1·3.3·3.5절: 작업 키·호기 납품예정일·거래처 코드·재작업 납기·11-29 실적
    import uuid
    from datetime import date

    from mes.modules.md.models import MdCust

    def key(wbs_no):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"plant-demo/HRS-260202-001/{wbs_no}"))

    with demo() as s:
        plans = {p.erp_plan_no: p for p in s.scalars(select(WoPlan))}
        for no in ("202611150001", "202611150002", "202611150003"):  # 2호기
            p = plans[no]
            assert (p.wbs_no, p.wbs_key, p.unit_due_date) == ("4.5.3", key("4.5.3"), date(2027, 2, 28))
        p3 = plans["202612060001"]  # 3호기: 고압 모듈 용접은 4.9.3
        assert (p3.wbs_no, p3.wbs_key, p3.unit_due_date) == ("4.9.3", key("4.9.3"), date(2027, 5, 31))
        rw = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == "202612120001")).one()
        assert str(rw.due_date) == "2026-12-21"
        custs = {c.cust_name: c for c in s.scalars(select(MdCust))}
        assert custs["청솔에너지(주)"].cust_cd == "C00001" and custs["누리검사기술(주)"].cust_cd == "C00005"
        assert custs["청솔에너지(주)"].biz_reg_no.startswith("999990021") and custs["누리검사기술(주)"].biz_reg_no.startswith("999990065")
        r = s.scalars(select(PpResult).where(PpResult.result_no == "WR202611290002")).one()  # 03 7.22절 견본과 같은 값(2026-12-11: 13:02 시작)
        assert float(r.labor_hr) == 3.66667 and (str(r.start_at), str(r.end_at)) == ("2026-11-29 13:02:00", "2026-11-29 16:42:00")
        # 11월 용접 WC 공수(ERP 06 7.4절 배부 기준, ERP는 작업자별 노무 IF-MES-04를 더한다): 1호기 115.8 : 2호기 77.2 : P2 193.0 = 3 : 2 : 5
        # (사람마다 정수 분의 소수 5자리 시간 합. 실적 머리의 공수는 사람 합을 다시 반올림해 2호기 두 사람 실적에서 끝수가 다를 수 있다)
        from decimal import Decimal

        from mes.modules.pp.models import PpResultWorker

        tot: dict[str, Decimal] = {}
        for rr in s.scalars(select(PpResult).where(PpResult.result_no.like("WR202611%"))):
            wo = s.get(WoWorkorder, rr.wo_seq).erp_wo_no
            if wo in ("202610240001", "202611160001", "202611160003", "202610260004"):
                k = {"202610240001": "1호기", "202610260004": "P2"}.get(wo, "2호기")
                for pw in s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == rr.result_seq)):
                    tot[k] = tot.get(k, Decimal(0)) + Decimal(str(pw.labor_hr))
        assert tot == {"1호기": Decimal("115.8"), "2호기": Decimal("77.2"), "P2": Decimal("193")}, tot


def test_material_cert_files_are_the_ones_erp_sent(demo):  # IF-MES-09의 성적서 파일: ERP가 실제로 보낸 참조(이름·크기·해시)로 받아 ERP 파일 조회로 가져온다
    from mes.demo_util import fixture_issue
    from mes.modules.mt.models import MtIssue
    from mes.modules.sy.models import SyAttachFile

    with demo() as s:
        for out_no in ("202611170006", "202611180004", "202612150003"):
            sent = {r["out_serl"]: r for r in fixture_issue(out_no)["payload"]["rows"]}
            for serl, row in sent.items():
                assert len(row["files"]) == 1, (out_no, serl)  # 수입검사 때 ERP가 Lot에 올린 성적서 한 장
                iss = s.scalars(select(MtIssue).where(MtIssue.erp_out_no == out_no, MtIssue.erp_out_serl == serl)).one()
                got = list(s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == iss.attach_group_seq,
                                                                SyAttachFile.is_deleted == False).order_by(SyAttachFile.serl)))  # noqa: E712
                assert iss.file_count == 1 and len(got) == 1
                f, ref = got[0], row["files"][0]
                assert (f.file_name, f.erp_size, f.erp_hash, f.erp_file_ref) == (ref["file_name"], ref["file_size"], ref["file_hash"], ref["url"])
                assert f.fetch_status == "완료" and f.file_hash == ref["file_hash"] and f.file_size == ref["file_size"]
                assert ref["file_name"] == f"{row['mill_cert_no']}.pdf"
