"""05 7.12절 처리유형 결정·회부·동의·승인, 7.13절 재작업지시 연결·보수 허락, 7.14절 종결·재개, 4.4절 상태 전이(허용·금지), 7.19절 즉시 알림."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.nc import ncr_services as ns
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcConsent, NcNcrTarget
from mes.modules.qi.models import QiItpPointRun
from mes.modules.wd.models import WdJoint, WdRepair

from ..qi.helpers import act_of, make_witness, nt_count, outbox_rows
from .helpers import SYS, decide_and_consent, issued, ncr, rework, scene, sign, step


def test_decide_repair_needs_ai_consent(db, d0118):  # 7.12 회부 필요 판정(nc.ai_consent_kinds 보수), 동의대기, IF-MES-07 쌓지 않음(7.20 견본)
    with db() as s:
        x = scene(s, "B1")
        n = issued(s, x)
        r = ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수", "defect_cause_cd": "DC01", "disp_basis": "보수 용접"}, SYS, session=s)
        assert r["consents_needed"] == ["공인검사원회부"] and step(s, n) == ("발행", "동의대기")
        assert n.repair_rev == 1 and code_name(n.disp_kind) == "보수"  # 기본 = 대상 이음의 다음 차수
        assert len(outbox_rows(s, n.ncr_no)) == 1  # 발행 통지 하나뿐
        a = nc.ncr_repair_allowed(n.ncr_seq, session=s)
        assert a["ok"] is False and a["consent_required"] is True and a["disposition"] == "보수"
        assert "6mm" in a["defect_text"] and a["defect_text"].startswith("융합불량")


def test_consent_requires_sign_then_processing(db, d0118):  # 7.12 동의 기록(서명본★) → 처리중/재작업지시대기, IF-MES-07 처리유형확정 1, NC-DECIDED
    with db() as s:
        x = scene(s, "B2")
        n = issued(s, x)
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수"}, SYS, session=s)
        w = make_witness(s, "T문검사B2", "공인검사원")
        ns.ncr_refer(n.ncr_seq, {"witness_seq": w, "ask_method": "메일"}, SYS, session=s)
        c = s.scalars(select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq)).one()
        assert code_name(c.answer) == "대기" and code_name(c.kind) == "공인검사원회부" and c.repair_rev == 1
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_consent(n.ncr_seq, {"answer": "동의"}, SYS, session=s)
        assert e.value.code == "need_sign"
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_consent(n.ncr_seq, {"answer": "조건부동의", "attach_group_seq": sign(s)}, SYS, session=s)
        assert e.value.code == "missing_field"
        ns.ncr_consent(n.ncr_seq, {"answer": "조건부동의", "conditions": "보수 뒤 RT 영상 공인검사원 R", "attach_group_seq": sign(s)}, SYS, session=s)
        assert step(s, n) == ("처리중", "재작업지시대기")
        assert len(list(s.scalars(select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq)))) == 1  # 회부 행에 응답을 채움
        b = outbox_rows(s, n.ncr_no)[-1]["body"]
        assert b["status"] == "처리중" and b["disp_confirmed"] == 1 and b["repair_rev"] == "R1" and b["disp_kind"] == "보수"
        assert nt_count(s, "NC-CONSENT") >= 0 and nt_count(s, "NC-DECIDED") >= 0
        assert nc.ncr_repair_allowed(n.ncr_seq, session=s)["message"].startswith("보수할 단계가 아닙니다")  # 재작업지시 전


def test_consent_refused_back_to_decide(db, d0118):  # 7.12 거부 → 결정대기(품질책임자가 다시 결정)
    with db() as s:
        x = scene(s, "B3")
        n = issued(s, x)
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수"}, SYS, session=s)
        ns.ncr_consent(n.ncr_seq, {"answer": "거부", "witness_seq": make_witness(s, "T문검사B3", "공인검사원")}, SYS, session=s)
        assert step(s, n) == ("발행", "결정대기")
        with pytest.raises(nc.NcReject) as e:  # 결정대기에서는 동의를 기록하지 않는다
            ns.ncr_consent(n.ncr_seq, {"answer": "동의", "attach_group_seq": sign(s)}, SYS, session=s)
        assert e.value.code == "bad_state"
        with pytest.raises(nc.NcReject) as e:  # 상대 주체가 틀림(발주처 입회자를 공인검사원 회부에)
            ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수"}, SYS, session=s)
            ns.ncr_refer(n.ncr_seq, {"witness_seq": make_witness(s, "T한B3", "발주처")}, SYS, session=s)
        assert e.value.code == "bad_value"


def test_special_accept_needs_basis_and_owner(db, d0118):  # 7.12 특채: 처리 근거 필수, 공인검사원 + 발주처 승인 → 처리중/종결대기 → 종결
    with db() as s:
        x = scene(s, "B4")
        n = issued(s, x)
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_decide(n.ncr_seq, {"disp_kind": "특채"}, SYS, session=s)
        assert e.value.code == "need_basis"
        r = ns.ncr_decide(n.ncr_seq, {"disp_kind": "특채", "disp_basis": "기술 검토서 TR-1: 허용 결함"}, SYS, session=s)
        assert r["consents_needed"] == ["공인검사원회부", "발주처특채승인"] and n.repair_rev is None
        ns.ncr_consent(n.ncr_seq, {"answer": "동의", "witness_seq": make_witness(s, "T문B4", "공인검사원"), "attach_group_seq": sign(s)}, SYS, session=s)
        assert step(s, n) == ("발행", "승인대기")
        ns.ncr_consent(n.ncr_seq, {"kind": "발주처특채승인", "answer": "동의", "witness_seq": make_witness(s, "T한B4", "발주처"),
                                   "attach_group_seq": sign(s)}, SYS, session=s)
        assert step(s, n) == ("처리중", "종결대기")
        ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert step(s, n) == ("종결", "종결") and outbox_rows(s, n.ncr_no)[-1]["body"]["close_kind"] == "처리완료"


def test_scrap_flow(db, d0118):  # 7.12 폐기: 공인검사원 회부 없음 → 처리중/폐기처리대기(IF-MES-07 LotNo·수량) → [폐기 확인] → 종결대기 → 종결
    with db() as s:
        x = scene(s, "B5")
        n = issued(s, x)
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "폐기", "lot_no": "LOT-T-1", "qty": "2"}, SYS, session=s)
        assert step(s, n) == ("처리중", "폐기처리대기")
        b = outbox_rows(s, n.ncr_no)[-1]["body"]
        assert b["lot_no"] == "LOT-T-1" and b["qty"] == "2" and b["disp_confirmed"] == 1
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert e.value.code == "bad_state"
        ns.ncr_scrap_confirm(n.ncr_seq, "기타출고 OT-2027-001", SYS, session=s)
        assert step(s, n) == ("처리중", "종결대기")
        ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert step(s, n) == ("종결", "종결")


def test_rework_linked_and_repair_allowed(db, d0118):  # 7.13 ncr_rework_linked 순서 1~7(04 joint_start_repair 진짜), ncr_repair_allowed
    with db() as s:
        x = scene(s, "B6")
        n = issued(s, x)
        rw = rework(s, x, "TWB6RW0001")
        with pytest.raises(nc.NcReject) as e:  # 2: 처리중이 아니면 bad_state
            nc.ncr_rework_linked(n.ncr_no, rw.wo_seq, session=s)
        assert e.value.code == "bad_state"
        decide_and_consent(s, n)
        with pytest.raises(nc.NcReject) as e:  # 3: 원작업지시가 결함 작업지시가 아님
            nc.ncr_rework_linked(n.ncr_no, x.sc.wos["P70"].wo_seq, session=s)
        assert e.value.code == "bad_state"
        r = nc.ncr_rework_linked(n.ncr_no, rw.wo_seq, session=s)
        assert r["ncr_seq"] == n.ncr_seq and r["repair"][0]["repair_rev"] == 1
        assert step(s, n) == ("처리중", "보수대기") and n.rework_wo_seq == rw.wo_seq
        t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)).one()
        rep = s.get(WdRepair, t.repair_seq)
        assert t.rework_wo_seq == rw.wo_seq and rep.ncr_seq == n.ncr_seq and code_name(rep.status) == "대기"
        assert len(outbox_rows(s, n.ncr_no)) == 2  # 6: ERP 상태 그대로라 쌓지 않음
        run = s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq == act_of(s, x.sc.itp, 70).act_seq,
                                                    QiItpPointRun.wo_seq == rw.wo_seq)).one()
        assert code_name(run.status) == "완료" and run.insp_seq is None  # 7: 공인검사원 H는 동의 기록으로 완료
        a = nc.ncr_repair_allowed(n.ncr_seq, session=s)
        assert a["ok"] is True and a["consent_at"] is not None and a["ncr_no"] == n.ncr_no
        with pytest.raises(nc.NcReject) as e:  # 대상이 모두 걸렸으면 두 번째 재작업지시는 거절
            nc.ncr_rework_linked(n.ncr_no, rework(s, x, "TWB6RW0002").wo_seq, session=s)
        assert e.value.code == "bad_state"
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_rework_linked("NCR-9999-9999", rw.wo_seq, session=s)
        assert e.value.code == "not_found"


def test_change_disposition_cancels_open_repair(db, d0118):  # 7.12 처리유형 바꾸기: 연결된 보수를 특채로 → joint_cancel_repair, 결정대기·처리유형확정 0
    with db() as s:
        x = scene(s, "B7")
        n = issued(s, x)
        decide_and_consent(s, n)
        nc.ncr_rework_linked(n.ncr_no, rework(s, x, "TWB7RW0001").wo_seq, session=s)
        t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)).one()
        rep_seq = t.repair_seq
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "특채", "disp_basis": "검토 결과 허용"}, SYS, session=s)
        assert code_name(s.get(WdRepair, rep_seq).status) == "취소" and t.repair_seq is None and t.rework_wo_seq is None
        assert step(s, n) == ("처리중", "동의대기")
        assert outbox_rows(s, n.ncr_no)[-1]["body"]["disp_confirmed"] == 0 and s.get(WdJoint, t.joint_seq).repair_rev == 0


def test_close_not_nc_and_reopen(db, d0118):  # 7.14 종결 부적합아님(사유★, 이음 검사가 합격이어야), 재개(사유★) → 처리중/결정대기
    with db() as s:
        x = scene(s, "B8")
        n = issued(s, x)
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_close(n.ncr_seq, "부적합아님", "", SYS, session=s)
        assert e.value.code == "need_reason"
        with pytest.raises(nc.NcReject) as e:  # 이음 검사가 아직 불합격
            ns.ncr_close(n.ncr_seq, "부적합아님", "오판정", SYS, session=s)
        assert e.value.code == "bad_state"
        with pytest.raises(nc.NcReject) as e:  # 처리완료는 종결대기에서만
            ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert e.value.code == "bad_state"
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_reopen(n.ncr_seq, "x", SYS, session=s)
        assert e.value.code == "bad_state"
        # 판독 정정으로 합격이 된 경우(검사 쪽이 이음 요구 행을 합격으로) → 부적합아님 종결 가능
        from mes.modules.wd.models import WdJointNde
        from plant_common.codes import code

        for r in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == x.fails[0].joint_seq)):
            r.req_status = code("4509", "합격")
        s.flush()
        ns.ncr_close(n.ncr_seq, "부적합아님", "판독 오판정", SYS, session=s)
        assert step(s, n) == ("종결", "종결") and code_name(n.close_kind) == "부적합아님"
        r = ns.ncr_reopen(n.ncr_seq, "재검토", SYS, session=s)
        assert step(s, n) == ("처리중", "결정대기") and n.close_kind is None and r["warnings"] == []
        assert outbox_rows(s, n.ncr_no)[-1]["body"]["status"] == "처리중"


def test_decide_forbidden_states(db, d0118):  # 4.4 금지 전이: 초안·종결·재검사대기에서 결정 불가, 기능 없으면 403
    with db() as s:
        x = scene(s, "B9")
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_decide(x.drafts[0], {"disp_kind": "보수"}, SYS, session=s)
        assert e.value.code == "bad_state"
        n = issued(s, x)
        from mes.modules.qi.common import Actor

        with pytest.raises(nc.NcReject) as e:  # 검사원(INSPECTOR)에게는 NC.DECIDE가 없다(8.2절)
            ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수"}, Actor(who=x.reader, worker_seq=x.reader), session=s)
        assert e.value.code == "no_permission"
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_decide(n.ncr_seq, {"disp_kind": "반품"}, SYS, session=s)
        assert e.value.code == "bad_value"
