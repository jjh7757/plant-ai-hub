"""ERP 01 4.6·7.9절 결재 연동 공통 처리와 7.10절 수신 서명·순번 (IF-GW-02·03·04·05).

시험용 원천 문서 `tt_appr_doc`와 시험 전용 결재 문서 종류 `TestDoc`(본문·확정 처리 포함)를 여기서 만든다.
실제 문서 종류(Slip 등)는 02·03·05 모듈이 화면과 처리를 붙이므로 빌려 쓰지 않는다.
"""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import approval as reg
from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfAccount, IfLog, IfOutbox
from erp.modules.sy import appr
from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyApprLinkEvent, SyUser
from erp.modules.sy.seed.s120_menus import add_program
from erp.modules.sy.seed.s130_groups import grant
from erp.modules.sy.seed.s170_confirm_appr import add_appr_program

from ..testmodels import TtApprDoc

FAIL = {"on": False}


@reg.appr_body("TestDoc.body")
def _body(s, doc_seq):
    d = s.get(TtApprDoc, doc_seq)
    return reg.ApprBody(head=[{"key": "amount", "label": "결재금액", "value": d.amount}],
                        spec={"cols": [], "rows": [], "total": {}}, amount=d.amount)


@reg.appr_confirm("결재연동시험확정")
def _confirm(s, doc_seq, confirmer):
    if FAIL["on"]:
        from plant_common.errors import Conflict as C

        raise C("마감된 달입니다")
    d = s.get(TtApprDoc, doc_seq)
    d.status = code("1018", "확정")
    return {"slip_no": d.doc_no, "acct_slip_no": "20261209-0001"}


FAILED_SEEN: list = []
HOOK = {"raise": False}


@reg.appr_confirm_failed("결재연동시험확정")
def _confirm_failed(s, doc_seq, reason):
    """확정 실패 뒤 처리: 되돌림 뒤라 여기서 쓴 값은 남는다(시험 문서에는 사유 칸이 없어 금액 칸에 표시)."""
    FAILED_SEEN.append((doc_seq, reason))
    s.get(TtApprDoc, doc_seq).amount = 7
    if HOOK["raise"]:
        from plant_common.errors import Conflict as C

        raise C("뒤처리도 실패")


@pytest.fixture()
def setup(app, db, make_user):
    """시험 결재 문서 종류(TestDoc)를 만들어 시험 문서 화면에 연결하고, 기안자 사용자와 그룹웨어 받음 키를 만든다."""
    with db() as s:
        add_program(s, "FrmWTTDoc", "시험문서", "입력", 1, "회계")
        from erp.modules.sy.models import SyProcMenuItem, SyProcMenu, SyProgram

        m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == "OPR-010")).one()
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWTTDoc")).one()
        s.add(SyProcMenuItem(proc_menu_seq=m.proc_menu_seq, serl=99, disp_name="시험", elem_kind=code("1013", "직접 입력"),
                             program_seq=p.program_seq))
        s.add(SyApprDocCfg(use_yn=True, sort_order=99, doc_kind_cd="TestDoc", doc_kind_name="시험결재문서", confirm_yn=True,
                           confirm_name="결재연동시험확정", cancel_check_level=1, progress_yn=False, print_service="TestDoc.body",
                           gw_form_cd="ERP_TEST", gw_form_name="시험 결재문서(연동)",
                           title_format="{문서명}_{부서}_{문서번호}"))
        s.flush()
        add_appr_program(s, "TestDoc", "FrmWTTDoc", "doc_seq", "doc_no", "tt_appr_doc")
        doc = TtApprDoc(doc_no="20261209-0001", amount=1_100_000, appr_status=code("1008", "상신전"))
        s.add(doc)
        acct = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        raw = accounts.issue_key(acct)
        s.flush()
        doc_seq = doc.doc_seq
    make_user("drafter", ["관리자"])  # 관리자 = [운영] 전사정보 RW
    FAIL["on"] = False
    FAILED_SEEN.clear()
    HOOK["raise"] = False
    return {"doc_seq": doc_seq, "sign_key": derive_sign_key(raw), "raw": raw}


def _event(client, sk, link_or_payload: dict, serl: int, kind: str, **extra):
    body = json.dumps({**link_or_payload, "event_serl": serl, "event_kind": kind,
                       "event_at": clock.now().isoformat(), **extra}).encode()
    h = sign_headers("gw-to-erp", sk, body, method="POST", url="/if/v1/gw/approval-events")
    return client.post("/if/v1/gw/approval-events", content=body, headers=h)


def _doc(db, seq):
    with db() as s:
        return s.get(TtApprDoc, seq)


def test_full_flow_submit_to_confirm(app, client, setup, login_as, db):
    c = login_as("drafter")
    seq = setup["doc_seq"]
    r = c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    assert r.status_code == 200, r.text
    assert "#" in r.json()["open_url"] and r.json()["result"]["appr_round"] == 1
    gwfake: appr.FakeGw = appr.gw()
    sent = gwfake.calls[-1][1]
    assert sent["doc_kind_cd"] == "TestDoc" and sent["erp_doc_no"] == "20261209-0001" and sent["appr_round"] == 1
    assert sent["gw_form_cd"] == "ERP_TEST" and sent["amount"] == 1_100_000 and sent["drafter_emp_no"] == "Edrafter"
    # 작성중에는 원천 문서를 고칠 수 없다(4.6절)
    with db() as s:
        with pytest.raises(Conflict):
            appr.assert_editable("TestDoc", seq, code("1008", "상신전"), session=s)
        # compose_url은 기록에 남기지 않는다
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-02")).one()
        assert "#" not in (log.body or "") and log.body_is_summary
    base = {"appr_doc_id": "GW20261209-000001", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}
    assert _event(client, setup["sign_key"], base, 1, "상신", actor_emp_no="Edrafter", drafter_emp_no="Edrafter").status_code == 200
    assert _doc(db, seq).appr_status == code("1008", "결재중")
    assert _event(client, setup["sign_key"], base, 2, "보류").status_code == 200
    assert _doc(db, seq).appr_status == code("1008", "보류")
    # 이미 처리한 순번은 무시(연동 계약 6절 "순서")
    r = _event(client, setup["sign_key"], base, 2, "반려")
    assert r.status_code == 200 and r.json()["skipped"] == 1
    assert _doc(db, seq).appr_status == code("1008", "보류")
    _event(client, setup["sign_key"], base, 3, "승인", line_kind="결재")
    assert _doc(db, seq).appr_status == code("1008", "결재중")  # 보류 뒤 승인 → 결재중
    _event(client, setup["sign_key"], base, 4, "협조", line_kind="협조")
    r = _event(client, setup["sign_key"], base, 5, "완료", appr_doc_no="SLP-2026-0001",
               final_approver_emp_no="Edrafter", final_actor_emp_no="Edrafter")
    assert r.status_code == 200, r.text
    d = _doc(db, seq)
    assert d.appr_status == code("1008", "결재완료") and d.status == code("1018", "확정") and d.appr_round == 1
    with db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "결재완료") and link.appr_doc_no == "SLP-2026-0001"
        assert [e.event_kind for e in s.scalars(select(SyApprLinkEvent).order_by(SyApprLinkEvent.event_serl))] == \
            ["상신", "보류", "승인", "협조", "완료"]
        reply = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")).one()
        p = json.loads(reply.payload)
        assert p["reply_kind"] == "확정성공" and p["reply_serl"] == 1 and p["slip_no"] == "20261209-0001"
    # 결재상태 팝업: 그룹웨어가 404면 받은 이벤트로 그린다
    st = c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").json()
    assert st["head"]["appr_doc_no"] == "SLP-2026-0001" and len(st["steps"]) == 5 and st["head"]["status"] == "결재완료"
    # 확정취소 → 상신전, IF-GW-04 확정취소(회신 순번 2), 다시 상신하면 회차 2
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "drafter")).one()
        from plant_common.web import Principal

        appr.cancel_confirmed("TestDoc", seq, Principal(user_seq=u.user_seq, user_id="drafter", user_name="drafter님"),
                              "금액 정정", session=s)
    assert _doc(db, seq).appr_status == code("1008", "상신전")
    r = c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    assert r.json()["result"]["appr_round"] == 2


def test_status_reads_gw_design_keys(client, setup, login_as, monkeypatch):
    """IF-GW-05 응답은 그룹웨어 04 7.8절의 이름(dept_name, acted_at, acting{emp_no, name})으로 온다."""
    from plant_common.integration.client import IfResponse

    c = login_as("drafter")
    seq = setup["doc_seq"]
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").status_code == 200
    body = {"header": {"appr_doc_no": "SLP-2026-0009"}, "view_url": "http://localhost:8400/approval/doc/1",
            "lines": [
                {"step": 0, "kind": "기안", "emp_no": "Edrafter", "name": "기안자", "dept_name": "구매팀",
                 "status": "상신", "acted_at": "2026-12-09T09:20:11+09:00", "comment": "상신합니다", "acting": None},
                {"step": 1, "kind": "결재", "emp_no": "E1", "name": "팀장", "dept_name": "PM팀", "status": "승인",
                 "acted_at": "2026-12-09T11:05:40+09:00", "comment": "", "acting": {"emp_no": "E2", "name": "대결자"}},
                {"step": 2, "kind": "결재", "name": "옛이름", "dept": "옛부서", "status": "대기", "handled_at": "x",
                 "acting_name": "옛대결"}]}
    monkeypatch.setattr(appr.gw(), "approval_status",
                        lambda params: IfResponse(200, body, json.dumps(body, ensure_ascii=False), 1, "rid"))
    st = c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").json()
    assert st["source"] == "gw" and st["head"]["appr_doc_no"] == "SLP-2026-0009"
    s0, s1, s2 = st["steps"]
    # 처리일시는 다른 화면과 같은 `YYYY-MM-DD HH:MM:SS`(한국 표준시)로 보인다. 읽을 수 없는 값은 그대로
    assert (s0["dept"], s0["handled_at"], s0["handler"]) == ("구매팀", "2026-12-09 09:20:11", "기안자")
    assert (s1["dept"], s1["handled_at"], s1["handler"]) == ("PM팀", "2026-12-09 11:05:40", "팀장 (대결 대결자)")
    assert (s2["dept"], s2["handled_at"], s2["handler"]) == ("옛부서", "x", "옛이름 (대결 옛대결)")


def test_status_time_is_kst_text(client, setup, login_as, monkeypatch, db):
    """결함: 그룹웨어 응답의 ISO 일시(`+09:00`, UTC)를 그대로 보였다. 한국 표준시 `YYYY-MM-DD HH:MM:SS`로 바꿔 보인다.
    그룹웨어가 404면 ERP가 받은 이벤트로 그리는 길도 같은 꼴이다."""
    from plant_common.integration.client import IfResponse

    c = login_as("drafter")
    seq = setup["doc_seq"]
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").status_code == 200
    body = {"header": {}, "lines": [
        {"step": 0, "kind": "기안", "name": "가", "status": "상신", "acted_at": "2027-01-15T14:20:08+09:00"},
        {"step": 1, "kind": "결재", "name": "나", "status": "승인", "acted_at": "2027-01-15T05:21:09.123456Z"},
        {"step": 2, "kind": "결재", "name": "다", "status": "대기", "acted_at": None}]}
    monkeypatch.setattr(appr.gw(), "approval_status", lambda params: IfResponse(200, body, "", 1, "rid"))
    st = c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").json()
    assert [x["handled_at"] for x in st["steps"]] == ["2027-01-15 14:20:08", "2027-01-15 14:21:09", None]
    monkeypatch.undo()
    base = {"appr_doc_id": "GWT1", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}
    _event(client, setup["sign_key"], base, 1, "상신", event_at="2027-01-15T14:20:08+09:00")
    st = c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").json()  # FakeGw는 404 → ERP 이벤트로 그린다
    assert st["source"] == "erp" and st["steps"][0]["handled_at"] == "2027-01-15 14:20:08"


def test_status_call_is_logged_as_sent(client, setup, login_as, db):
    """결함: IF-GW-05 호출을 ERP `if_log`에 남기지 않았다(연동 계약 6절 "기록: 보낸 쪽과 받은 쪽 모두").
    보냄 기록 한 줄, 본문은 요약(문서 종류·ERP 문서 번호·회차·조회자)."""
    c = login_as("drafter")
    seq = setup["doc_seq"]
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").status_code == 200
    assert c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status?round=1").status_code == 200
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-05")).one()
        assert log.direction == accounts.direction_code("보냄") and log.account_id == "erp-to-gw"
        assert log.if_key == "TestDoc|20261209-0001|1" and log.http_status == 404 and log.request_id
        assert log.body_is_summary and json.loads(log.body) == {"doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001",
                                                                "appr_round": 1, "req_emp_no": "Edrafter"}


def test_confirm_failure_then_reconfirm(client, setup, login_as, db):
    c = login_as("drafter")
    seq = setup["doc_seq"]
    c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    base = {"appr_doc_id": "GW1", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}
    _event(client, setup["sign_key"], base, 1, "상신")
    FAIL["on"] = True
    assert _event(client, setup["sign_key"], base, 2, "완료").status_code == 200  # 업무 실패여도 수신은 200
    assert _doc(db, seq).appr_status == code("1008", "결재중")
    with db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "확정실패") and "마감" in link.confirm_error
        link_seq = link.link_seq
    FAIL["on"] = False
    with db() as s:
        from plant_common.web import Principal

        res = appr.reconfirm(link_seq, Principal(user_seq=1, user_id="admin", user_name="admin"), session=s)
    assert res["message"] == "확정했습니다."
    with db() as s:
        replies = [json.loads(r.payload) for r in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")
                                                            .order_by(IfOutbox.outbox_seq))]
    assert [(r["reply_kind"], r["reply_serl"]) for r in replies] == [("확정실패", 1), ("확정성공", 2)]


def test_confirm_failed_hook_writes_after_rollback(client, setup, login_as, db):  # 7.9 확정 실패 사유를 원천 문서에
    c = login_as("drafter")
    seq = setup["doc_seq"]
    c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    base = {"appr_doc_id": "GW1", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}
    _event(client, setup["sign_key"], base, 1, "상신")
    FAIL["on"] = True
    assert _event(client, setup["sign_key"], base, 2, "완료").status_code == 200
    assert FAILED_SEEN == [(seq, "마감된 달입니다")]
    d = _doc(db, seq)
    assert d.amount == 7 and d.status is None and d.appr_status == code("1008", "결재중")  # 확정의 쓰기는 되돌리고 뒤처리는 남는다
    with db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "확정실패") and link.confirm_error == "마감된 달입니다"
        link_seq = link.link_seq
    # 뒤처리가 AppError로 실패해도 그 쓰기만 되돌리고 확정 실패 기록·회신은 그대로
    HOOK["raise"] = True
    with db() as s:
        s.get(TtApprDoc, seq).amount = 1
    with db() as s:
        from plant_common.web import Principal

        res = appr.reconfirm(link_seq, Principal(user_seq=1, user_id="admin", user_name="admin"), session=s)
    assert res["message"].startswith("확정하지 못했습니다") and _doc(db, seq).amount == 1
    with db() as s:
        link = s.get(SyApprLink, link_seq)
        assert link.link_status == code("1009", "확정실패") and link.confirm_error == "마감된 달입니다"
        replies = [json.loads(r.payload)["reply_kind"] for r in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")
                                                                         .order_by(IfOutbox.outbox_seq))]
    assert replies == ["확정실패", "확정실패"]
    # 성공하면 부르지 않는다
    FAIL["on"], HOOK["raise"] = False, False
    FAILED_SEEN.clear()
    with db() as s:
        from plant_common.web import Principal

        appr.reconfirm(link_seq, Principal(user_seq=1, user_id="admin", user_name="admin"), session=s)
    assert FAILED_SEEN == [] and _doc(db, seq).status == code("1018", "확정")


def test_reject_resubmit_and_expired(client, setup, login_as, make_user, db):
    c = login_as("drafter")
    seq = setup["doc_seq"]
    c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    # 같은 기안자가 작성중에 다시 누르면 같은 회차(재발급)
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").json()["result"]["appr_round"] == 1
    # 다른 사용자는 막힌다
    make_user("other", ["관리자"])
    r = login_as("other").post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    assert r.status_code == 409 and "작성 중" in r.json()["message"]
    base = {"appr_doc_id": "GW2", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}
    _event(client, setup["sign_key"], base, 1, "상신")
    _event(client, setup["sign_key"], base, 2, "반려")
    assert _doc(db, seq).appr_status == code("1008", "반려")
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").json()["result"]["appr_round"] == 2
    # 유효 시각이 지난 작성중 건의 상신 이벤트는 409로 거절(그룹웨어가 회수로 닫는다)
    with db() as s:
        link = s.scalars(select(SyApprLink).where(SyApprLink.appr_round == 2)).one()
        link.compose_expires_at = clock.now() - timedelta(minutes=1)
    r = _event(client, setup["sign_key"], {**base, "appr_doc_id": "GW3", "appr_round": 2}, 1, "상신")
    assert r.status_code == 409 and r.json()["message"] == "만료"
    # 예약 작업 결재 작성중 만료
    with db() as s:
        assert appr.expire_composing(session=s) == 1


def test_submit_rejections(client, setup, login_as, db):
    c = login_as("drafter")
    seq = setup["doc_seq"]
    gwfake: appr.FakeGw = appr.gw()
    gwfake.next_status, gwfake.next_body = 422, {"result": "error", "code": "금액불일치", "message": "금액이 다릅니다"}
    r = c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    assert r.status_code == 409 and "금액" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyApprLink)).all() == []  # 422면 link를 지운다
    gwfake.next_status, gwfake.next_body = 409, {"code": "회차만료", "message": "회차가 끝났습니다"}
    c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit")
    with db() as s:
        assert s.scalars(select(SyApprLink)).one().link_status == code("1009", "만료")  # 만료로 남긴다
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").json()["result"]["appr_round"] == 2


def test_inbound_signature_rules(client, setup):
    # 7.10: 서명 키가 다르면 401, 같은 요청 ID는 409, 허용되지 않은 계정은 401
    base = {"appr_doc_id": "X", "doc_kind_cd": "TestDoc", "erp_doc_no": "none", "appr_round": 1, "event_serl": 1,
            "event_kind": "상신"}
    body = json.dumps(base).encode()
    bad = sign_headers("gw-to-erp", derive_sign_key("wrong-key-0000000000000"), body, method="POST", url="/if/v1/gw/approval-events")
    assert client.post("/if/v1/gw/approval-events", content=body, headers=bad).status_code == 401
    rid = str(uuid.uuid4())
    h = sign_headers("gw-to-erp", setup["sign_key"], body, method="POST", url="/if/v1/gw/approval-events", request_id=rid)
    assert client.post("/if/v1/gw/approval-events", content=body, headers=h).status_code == 404  # 연동 건 없음
    h2 = sign_headers("gw-to-erp", setup["sign_key"], body, method="POST", url="/if/v1/gw/approval-events", request_id=rid)
    r = client.post("/if/v1/gw/approval-events", content=body, headers=h2)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"
    h3 = sign_headers("mes-to-erp", setup["sign_key"], body, method="POST", url="/if/v1/gw/approval-events")
    assert client.post("/if/v1/gw/approval-events", content=body, headers=h3).status_code == 401


def test_doc_kind_seed(db):
    with db() as s:
        rows = {c.doc_kind_cd: c for c in s.scalars(select(SyApprDocCfg))}
    assert {"ApprovalReqPMS", "PjtBudget", "Slip", "ApprovalReq", "PjtOSContract"} <= set(rows)  # ERP 01 seed가 넣은 5개(다른 모듈이 더해도 된다)
    assert rows["ApprovalReq"].use_yn is False and rows["PjtBudget"].confirm_target == code("1020", "프로젝트실행예산")
    _ = HrEmp


# ---------------------------------------------------------------- 검토 지적(01 가): 문서 단위 권한, 이벤트 앞 상태, 확정자 문맥


def _flow_to_결재중(client, setup, c, serl_kind=()):
    seq = setup["doc_seq"]
    assert c.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").status_code == 200
    base = {"appr_doc_id": "GW-S1", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}
    assert _event(client, setup["sign_key"], base, 1, "상신", actor_emp_no="Edrafter", drafter_emp_no="Edrafter",
                  comment="상신 의견").status_code == 200
    return base


def test_submit_and_status_use_registered_doc_access(client, setup, login_as, make_user, monkeypatch):
    """`@appr_access`로 등록한 종류는 상신·상태 모두 본문·상태를 만들기 전에 문서 단위 검사를 거친다. 없는 문서도 같은 403."""
    from plant_common.errors import Forbidden

    seen: list = []

    def only_drafter(s, user, doc_seq):
        seen.append((user.user_id, doc_seq))
        if user.user_id != "drafter":
            raise Forbidden("이 문서의 권한이 없습니다.")

    monkeypatch.setitem(appr.ACCESS, "TestDoc", only_drafter)
    make_user("other", ["관리자"])  # 화면 권한은 같지만 문서 권한이 없다
    seq = setup["doc_seq"]
    o = login_as("other")
    gwfake: appr.FakeGw = appr.gw()
    n = len(gwfake.calls)
    assert o.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").status_code == 403
    assert o.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").status_code == 403
    assert o.post("/api/v1/sy/appr/TestDoc/999999/submit").status_code == 403  # 없는 문서도 권한 없음과 같다
    assert o.get("/api/v1/sy/appr/TestDoc/999999/status").status_code == 403
    assert len(gwfake.calls) == n  # 그룹웨어를 부르지도 않았다
    d = login_as("drafter")
    assert d.get("/api/v1/sy/appr/TestDoc/999999/status").status_code == 403
    assert d.post(f"/api/v1/sy/appr/TestDoc/{seq}/submit").status_code == 200
    assert d.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").status_code == 200
    assert ("drafter", seq) in seen


def test_status_masks_comments_of_secret_doc_when_drawn_by_erp(client, setup, login_as, db):
    c = login_as("drafter")
    base = _flow_to_결재중(client, setup, c)
    seq = setup["doc_seq"]
    plain = c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").json()["steps"]
    assert [x["comment"] for x in plain] == ["상신 의견"]
    with db() as s:
        s.scalars(select(SyApprLink)).one().sec_grade = 3  # 대외비
    steps = c.get(f"/api/v1/sy/appr/TestDoc/{seq}/status").json()["steps"]
    assert [x["comment"] for x in steps] == ["의견 비공개"]
    _ = base


def test_event_needs_matching_previous_state(client, setup, login_as, db):
    """이벤트마다 받을 수 있는 앞 상태가 있다. 어긋나면 409 `state_mismatch`이고 아무것도 바뀌지 않는다."""
    c = login_as("drafter")
    seq = setup["doc_seq"]
    sk = setup["sign_key"]
    base = _flow_to_결재중(client, setup, c)
    # 보류 중에 보류가 다시 오면 어긋난다
    assert _event(client, sk, base, 2, "보류").status_code == 200
    r = _event(client, sk, base, 3, "보류")
    assert r.status_code == 409 and r.json()["code"] == "state_mismatch"
    assert _event(client, sk, base, 3, "승인").status_code == 200
    r = _event(client, sk, base, 4, "완료", appr_doc_no="SLP-1", final_actor_emp_no="Edrafter", final_approver_emp_no="Edrafter")
    assert r.status_code == 200
    assert _doc(db, seq).appr_status == code("1008", "결재완료")
    n_reply = _count(db, IfOutbox, IfOutbox.if_no == "IF-GW-04")
    # 같은 순번의 재전송은 멱등
    assert _event(client, sk, base, 4, "완료").json()["skipped"] == 1
    # 새 순번의 완료·회수·반려·승인·보류는 결재완료에서 받지 않는다(확정이 두 번 돌거나 확정된 문서가 풀린다)
    for serl, kind in ((5, "완료"), (6, "회수"), (7, "반려"), (8, "승인"), (9, "보류")):
        r = _event(client, sk, base, serl, kind)
        assert r.status_code == 409 and r.json()["code"] == "state_mismatch", (kind, r.text)
    assert _doc(db, seq).appr_status == code("1008", "결재완료")
    assert _count(db, IfOutbox, IfOutbox.if_no == "IF-GW-04") == n_reply
    with db() as s:
        assert s.scalars(select(SyApprLink)).one().last_event_serl == 4


def test_event_rejected_after_recall(client, setup, login_as, db):
    c = login_as("drafter")
    sk = setup["sign_key"]
    base = _flow_to_결재중(client, setup, c)
    assert _event(client, sk, base, 2, "회수").status_code == 200
    r = _event(client, sk, base, 3, "완료")
    assert r.status_code == 409 and r.json()["code"] == "state_mismatch"
    assert _doc(db, setup["doc_seq"]).status is None  # 확정 처리가 돌지 않았다


def _count(db, model, *where):
    from sqlalchemy import func

    with db() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def test_confirm_runs_as_final_actor(client, setup, login_as, db):
    """확정 처리의 쓰기는 실제 처리자(완료 이벤트의 처리자)의 이름으로 남는다."""
    from erp.modules.sy.models import SyDataChangeLog

    c = login_as("drafter")
    seq = setup["doc_seq"]
    base = _flow_to_결재중(client, setup, c)
    r = _event(client, setup["sign_key"], base, 2, "완료", appr_doc_no="SLP-1", final_actor_emp_no="Edrafter",
               final_approver_emp_no="Edrafter")
    assert r.status_code == 200
    with db() as s:
        uid = s.scalars(select(SyUser).where(SyUser.user_id == "drafter")).one().user_seq
        d = s.get(TtApprDoc, seq)
        assert d.status == code("1018", "확정") and d.updated_by == uid
        logs = [lg for lg in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "tt_appr_doc")
                                       .order_by(SyDataChangeLog.log_seq)) if "status" in (lg.changes or "")]
        assert logs and logs[-1].worker_user_seq == uid and "결재확정" in (logs[-1].actor_label or "")
