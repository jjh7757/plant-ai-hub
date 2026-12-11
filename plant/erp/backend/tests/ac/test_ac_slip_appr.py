"""전표 결재 연동 `Slip` (ERP 05 4.3·7.4·9절, 연동 계약 4.1·5.1절): 본문·결재 중 잠금·자동 승인·승인 실패와 [승인재시도]."""

import json

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.ac.approvals.slip import main_project
from erp.modules.ac.models import AcSlip
from erp.modules.da.models import DaCust, DaSlipUnit
from erp.modules.ifm.models import IfAccount, IfOutbox
from erp.modules.sy import appr
from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyUser

from .slipfix import acc_unit, acct, cust, project, slip_type
from .slipkit import system_ctx

P = "/api/v1/ac/FrmWACSlip"


@pytest.fixture()
def gw(db):
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        raw = accounts.issue_key(a)
    return derive_sign_key(raw)


def _event(client, sk, base: dict, serl: int, kind: str, **extra):
    body = json.dumps({**base, "event_serl": serl, "event_kind": kind, "event_at": clock.now().isoformat(), **extra}).encode()
    return client.post("/if/v1/gw/approval-events", content=body, headers=sign_headers("gw-to-erp", sk, body, method="POST", url="/if/v1/gw/approval-events"))


def _new_slip(acc, db, *, with_project=True):
    """7.4절 견본처럼 일반전표(결재연동) 하나: (제)지급수수료·부가세대급금 / 미지급금. 프로젝트 행이 있으면 PM은 acc1."""
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        su = s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == unit)).one().slip_unit_seq
        pm = s.scalars(select(SyUser).where(SyUser.user_id == "acc1")).one().emp_seq
        p, _, _ = project(s, "HRS-G001", pm_emp_seq=pm)
        ids = dict(unit=unit, su=su, gen=slip_type(s, "일반전표").slip_type_seq, a1=acct(s, "52500").acct_seq, a2=acct(s, "13500").acct_seq,
                   a3=acct(s, "25300").acct_seq, c3=cust(s, "C00003").cust_seq, pjt=p.pjt_seq)
    r1 = {"_state": "A", "serl": 1, "acct_seq": ids["a1"], "dr_amt": 4_200_000, "cr_amt": 0, "summary": "비파괴검사"}
    if with_project:
        r1.update(cost_item_kind=code("3004", "프로젝트"), cost_item_seq=ids["pjt"])
    else:
        from .slipfix import other_cc

        with system_ctx(), db() as s:
            r1["cc_seq"] = other_cc(s).cc_seq
    rows = [r1, {"_state": "A", "serl": 2, "acct_seq": ids["a2"], "dr_amt": 420_000, "cr_amt": 0, "summary": "부가세"},
            {"_state": "A", "serl": 3, "acct_seq": ids["a3"], "dr_amt": 0, "cr_amt": 4_620_000, "summary": "미지급", "cust_seq": ids["c3"]}]
    head = {"_state": "A", "acc_unit_seq": ids["unit"], "slip_unit_seq": ids["su"], "slip_type_seq": ids["gen"], "acct_date": "2026-12-15"}
    r = acc.post(f"{P}/save", json={"head": head, "sheets": {"rows": rows}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["slip_seq"]


def test_title_format_seed():  # 7.4 제목형식(seed s645)
    from erp.modules.ac.seed.s645_ac_slip_appr import TITLE

    assert TITLE == "회계전표_{전표유형}_{전표번호}"


def test_submit_body_7_4(acc, db):  # 7.4 결재 본문·결재 금액(차변 합계, 부가세 포함)·프로젝트번호·PM 사번, 9절 IF-GW-02
    seq = _new_slip(acc, db)
    r = acc.post(f"/api/v1/sy/appr/Slip/{seq}/submit")
    assert r.status_code == 200, r.text
    sent = appr.gw().calls[-1][1]
    with db() as s:
        slip = s.get(AcSlip, seq)
        no = slip.slip_no
        assert s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == "Slip")).one().title_format == "회계전표_{전표유형}_{전표번호}"
    assert sent["doc_kind_cd"] == "Slip" and sent["erp_doc_no"] == no and sent["title"] == f"회계전표_일반전표_{no}"
    assert sent["amount"] == 4_620_000 and sent["confirm_name"] == "전표승인" and sent["gw_form_cd"] == "ERP_SLIP"
    assert sent["pjt_no"] == "HRS-G001" and sent["pjt_pm_emp_no"] == "Eacc1"
    head = {h["key"]: h["value"] for h in sent["body"]["head"]}
    assert head == {"slip_no": no, "acct_date": "2026-12-15", "slip_type": "일반전표", "dept": "", "emp": "acc1님", "dr_total": 4_620_000}
    spec = sent["body"]["spec"]
    assert [c["key"] for c in spec["cols"]] == ["acct", "dr_amt", "cr_amt", "summary", "vendor", "pjt_no"]
    assert spec["rows"][0] == {"acct": "(제)지급수수료", "dr_amt": 4_200_000, "cr_amt": 0, "summary": "비파괴검사", "vendor": "",
                               "pjt_no": "HRS-G001"}
    assert spec["total"] == {"dr_amt": 4_620_000, "cr_amt": 4_620_000}


def test_submit_rejects_non_appr_type(acc, db):  # 결재연동이 아닌 유형은 상신하지 않는다
    seq = _new_slip(acc, db, with_project=False)
    with db() as s:
        s.get(AcSlip, seq).slip_type_seq = slip_type(s, "기초잔액").slip_type_seq
    r = acc.post(f"/api/v1/sy/appr/Slip/{seq}/submit")
    assert r.status_code == 409 and "결재연동 유형이 아니" in r.json()["message"]


def test_main_project_rule_7_4():  # 프로젝트가 둘 이상이면 차변 합이 가장 큰 것, 같으면 앞 행
    class R:
        def __init__(self, p, d):
            self.pjt_seq, self.dr_amt = p, d

    assert main_project([R(None, 9), R(1, 5), R(2, 7), R(1, 1)]) == 2
    assert main_project([R(3, 5), R(4, 5)]) == 3
    assert main_project([R(None, 1)]) is None


def test_flow_lock_complete_and_no_cancel_4_3(acc, client, gw, db):  # 상신 → 결재중 잠금 → 완료 → 자동 승인·IF-GW-04 → 승인취소 불가
    seq = _new_slip(acc, db)
    assert acc.post(f"/api/v1/sy/appr/Slip/{seq}/submit").status_code == 200
    with db() as s:
        no = s.get(AcSlip, seq).slip_no
    base = {"appr_doc_id": "GW-SLIP-1", "doc_kind_cd": "Slip", "erp_doc_no": no, "appr_round": 1}
    assert _event(client, gw, base, 1, "상신", drafter_emp_no="Eacc1").status_code == 200
    q = acc.post(f"{P}/query", json={"cond": {}, "key": {"slip_seq": seq}}).json()
    assert q["head"]["appr_disp"] == "전자결재진행중"
    r = acc.post(f"{P}/save", json={"head": {**q["head"], "remark": "고침"}, "sheets": {}})
    assert r.status_code == 409 and "결재 중" in r.json()["message"]  # 7.4 결재 중 잠금
    assert acc.post(f"{P}/delete", json={"key": {"slip_seq": seq}}).status_code == 409
    r = _event(client, gw, base, 2, "완료", appr_doc_no="APP-1", final_approver_emp_no="Eacc1", final_actor_emp_no="Eacc1")
    assert r.status_code == 200, r.text
    with db() as s:
        slip = s.get(AcSlip, seq)
        acc_user = s.scalars(select(SyUser).where(SyUser.user_id == "acc1")).one().user_seq
        assert slip.is_approved and slip.acct_slip_no.startswith("20261215-") and slip.approved_by == acc_user
        assert slip.appr_status == code("1008", "결재완료")
        p = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")).one().payload)
    assert p["reply_kind"] == "확정성공" and p["slip_no"] == no and p["acct_slip_no"] == slip.acct_slip_no
    assert p["confirm_name"] == "전표승인" and p["confirmer_emp_no"] == "Eacc1"
    assert set(p["result"]) == {"slip_no", "acct_slip_no", "confirmer", "confirmed_at", "erp_status"}
    assert p["result"]["erp_status"] == "전자결재진행완료" and p["result"]["confirmer"] == "acc1님"
    q = acc.post(f"{P}/query", json={"cond": {}, "key": {"slip_seq": seq}}).json()
    assert q["head"]["appr_disp"] == "전자결재진행완료"
    r = acc.post(f"{P}/actions/cancel_approve", json={"key": {"slip_seq": seq}})
    assert r.status_code == 409 and "결재로 승인" in r.json()["message"]  # 7.4 승인취소


def test_reject_and_recall_4_3(acc, client, gw, db):  # 반려 → 진행전·수정 가능, 회수 → 상신전
    seq = _new_slip(acc, db, with_project=False)
    acc.post(f"/api/v1/sy/appr/Slip/{seq}/submit")
    with db() as s:
        no = s.get(AcSlip, seq).slip_no
    base = {"appr_doc_id": "GW-SLIP-2", "doc_kind_cd": "Slip", "erp_doc_no": no, "appr_round": 1}
    _event(client, gw, base, 1, "상신")
    _event(client, gw, base, 2, "반려")
    h = acc.post(f"{P}/query", json={"cond": {}, "key": {"slip_seq": seq}}).json()["head"]
    assert h["appr_disp"] == "전자결재진행전" and h["appr_status_nm"] == "반려"
    assert acc.post(f"{P}/save", json={"head": {**h, "remark": "반려 뒤 고침"}, "sheets": {}}).status_code == 200


def test_confirm_failure_then_retry_7_4(acc, client, gw, db):  # 승인 검사 실패 → 결재중에 머묾·확정실패 회신 → 고친 뒤 [승인재시도]
    seq = _new_slip(acc, db, with_project=False)
    acc.post(f"/api/v1/sy/appr/Slip/{seq}/submit")
    with db() as s:
        no = s.get(AcSlip, seq).slip_no
    base = {"appr_doc_id": "GW-SLIP-3", "doc_kind_cd": "Slip", "erp_doc_no": no, "appr_round": 1}
    _event(client, gw, base, 1, "상신")
    with db() as s:
        s.get(DaCust, cust(s, "C00003").cust_seq).trade_status = code("1104", "거래중지")
    assert _event(client, gw, base, 2, "완료", final_actor_emp_no="Eacc1").status_code == 200
    with db() as s:
        slip = s.get(AcSlip, seq)
        assert not slip.is_approved and slip.appr_status == code("1008", "결재중")
        link = s.scalars(select(SyApprLink).where(SyApprLink.erp_doc_seq == seq)).one()
        assert link.link_status == code("1009", "확정실패") and "행 003의 거래처" in link.confirm_error
        s.get(DaCust, cust(s, "C00003").cust_seq).trade_status = code("1104", "거래중")
    r = acc.post("/api/v1/ac/FrmWACSlipList/actions/retry_approve", json={"rows": [{"slip_seq": seq}]})
    assert r.status_code == 200 and r.json()["message"].startswith("1건을 승인"), r.text
    with db() as s:
        assert s.get(AcSlip, seq).is_approved
        replies = [json.loads(x.payload) for x in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04").order_by(IfOutbox.outbox_seq))]
    assert [(x["reply_kind"], x["reply_serl"]) for x in replies] == [("확정실패", 1), ("확정성공", 2)]
    assert "거래중지" in replies[0]["reason"]

