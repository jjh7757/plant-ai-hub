"""결재연동현황조회 (ERP 01 5.61절) — 연동 건 목록, [이벤트]·[회신] 탭, [확정재실행], [결재상태], Jump [원천 문서]."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from plant_common import clock
from plant_common.codes import code

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from erp.modules.sy.models import SyAction, SyActionAuth, SyApprDocProg, SyApprLink

from ..sy import test_appr as base  # 시험용 원천 문서와 시험 결재 문서 종류(TestDoc)의 처리를 등록한다
from ..sy.test_appr import setup  # noqa: F401  (fixture)

P = "/api/v1/if/FrmWIFApprLinkList"
BASE = {"appr_doc_id": "GW20261209-000001", "doc_kind_cd": "TestDoc", "erp_doc_no": "20261209-0001", "appr_round": 1}


def _flow(client, setup, login_as, *, fail: bool):
    """상신 → 결재 이벤트 몇 건 → 완료. fail이면 확정 처리가 실패한다(확정실패)."""
    c = login_as("drafter")
    assert c.post(f"/api/v1/sy/appr/TestDoc/{setup['doc_seq']}/submit").status_code == 200
    sk = setup["sign_key"]
    ev = base._event
    assert ev(client, sk, BASE, 1, "상신", actor_emp_no="Edrafter", drafter_emp_no="Edrafter", line_no=0,
              line_kind="기안").status_code == 200
    ev(client, sk, BASE, 2, "승인", actor_emp_no="E900", actor_name="김결재", line_no=1, line_kind="결재", comment="검토 완료")
    ev(client, sk, BASE, 3, "협조", actor_emp_no="E901", actor_name="이협조", line_no=2, line_kind="협조",
       comment=None, comment_withheld=True)
    ev(client, sk, BASE, 4, "승인", actor_emp_no="E902", actor_name="대결자", line_no=3, line_kind="결재",
       acting_yn=True, orig_emp_no="E100", orig_name="박원결", comment="대결합니다")
    base.FAIL["on"] = fail
    r = ev(client, sk, BASE, 5, "완료", appr_doc_no="SLP-2026-0001", final_approver_emp_no="E100",
           final_actor_emp_no="Edrafter")
    assert r.status_code == 200, r.text
    return c


def _rows(admin, **cond):
    r = admin.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _detail(admin, link_seq):
    r = admin.post(f"{P}/query", json={"cond": {}, "key": {"link_seq": link_seq}, "from": "sheet1"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


# 5.61 화면 정의
def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "처리" and d["buttons"] == ["query"]
    assert [(a["id"], a["need"], a["scope"]) for a in d["actions"]] == [("reconfirm", "rw", "rows"), ("status", "read", "rows")]
    assert [(j["id"], j["label"]) for j in d["jumps"]] == [("to_source", "원천 문서")]
    sheets = {s["id"]: s for s in d["sheets"]}
    assert [c["label"] for c in sheets["sheet1"]["columns"] if not c.get("hidden")] == [
        "문서종류", "ERP문서번호", "상신회차", "결재연동상태", "결재문서번호", "기안자", "상신일시", "완료일시", "최종결재자",
        "확정결과", "확정오류", "회신상태"]
    assert [c["label"] for c in sheets["event"]["columns"]] == [
        "이벤트순번", "이벤트", "결재선순번", "처리구분", "처리자", "대결(원 결재자)", "처리일시", "의견", "수신일시"]
    assert [c["label"] for c in sheets["reply"]["columns"]] == ["회신순번", "구분", "사유", "확정자", "대기열 상태", "보낸 일시"]
    assert [t["label"] for t in d["tabs"]] == ["이벤트", "회신"] and sheets["sheet1"]["select_query"] is True
    assert [c["label"] for c in d["cond"]] == ["상신일자(부터)", "상신일자(까지)", "문서종류", "결재연동상태", "기안자", "ERP문서번호"]


def test_list_detail_and_conditions(admin, client, setup, login_as, db):  # noqa: F811
    _flow(client, setup, login_as, fail=True)
    rows = _rows(admin)
    assert len(rows) == 1
    r = rows[0]
    assert (r["doc_kind_name"], r["erp_doc_no"], r["appr_round"], r["link_status_nm"]) == ("시험결재문서", "20261209-0001", 1, "확정실패")
    assert r["appr_doc_no"] == "SLP-2026-0001" and r["drafter_nm"] == "drafter님(Edrafter)"
    assert r["confirm_result"] == "실패" and "마감된 달" in r["confirm_error"]
    assert r["submitted_at"] and r["finished_at"] and r["final_approver_nm"] == "E100"
    assert r["reply_state"] == "대기"  # 회신(IF-GW-04)이 아직 대기열에 있다
    # 조회조건
    today = clock.today().isoformat()
    assert len(_rows(admin, submitted_from=today, submitted_to=today)) == 1
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    assert _rows(admin, submitted_from=tomorrow) == []
    assert len(_rows(admin, doc_kind="TestDoc")) == 1 and len(_rows(admin, doc_kind="시험")) == 1 and _rows(admin, doc_kind="PjtBudget") == []
    assert len(_rows(admin, link_status=code("1009", "확정실패"))) == 1 and _rows(admin, link_status=code("1009", "결재완료")) == []
    assert len(_rows(admin, erp_doc_no="0001")) == 1 and _rows(admin, erp_doc_no="9999") == []
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Edrafter")).one()
        other = HrEmp(emp_no="Eother", emp_name="딴사람", emp_kind=code("2001", "내부사원"), work_status=code("2003", "재직"))
        s.add(other)
        s.flush()
        emp_seq, other_seq = emp.emp_seq, other.emp_seq
    assert len(_rows(admin, drafter_emp_seq=emp_seq)) == 1 and _rows(admin, drafter_emp_seq=other_seq) == []


# 5.61 탭 [이벤트]: 의견(통제기술 문서는 "의견 비공개"), 대결은 원 결재자를 보인다
def test_event_tab(admin, client, setup, login_as):  # noqa: F811
    _flow(client, setup, login_as, fail=False)
    link_seq = _rows(admin)[0]["link_seq"]
    events = _detail(admin, link_seq)["event"]["rows"]
    assert [e["event_serl"] for e in events] == [1, 2, 3, 4, 5]
    assert [e["event_kind"] for e in events] == ["상신", "승인", "협조", "승인", "완료"]
    by = {e["event_serl"]: e for e in events}
    assert by[1]["line_no"] == 0 and by[1]["line_kind"] == "기안"
    assert by[2]["actor_nm"] == "김결재" and by[2]["comment"] == "검토 완료" and by[2]["acting_orig"] is None
    assert by[3]["comment"] == "의견 비공개" and by[3]["line_kind"] == "협조"
    assert by[4]["acting_orig"] == "박원결(E100)" and by[4]["actor_nm"] == "대결자" and by[4]["line_no"] == 3
    assert by[2]["event_at"] and by[2]["received_at"]
    # 위 목록 조회는 아래 탭을 채우지 않는다(행을 고르면 채운다)
    assert "event" not in admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"link_seq": 99999}, "from": "sheet1"}).status_code == 404


# 5.61 규칙: [확정재실행]은 확정 처리를 다시 돌리고 회신 순번을 올려 다시 회신한다. 탭 [회신]
def test_reconfirm_and_reply_tab(admin, client, setup, login_as, db):  # noqa: F811
    c = _flow(client, setup, login_as, fail=True)
    link = _rows(admin)[0]
    replies = _detail(admin, link["link_seq"])["reply"]["rows"]
    assert [(r["reply_serl"], r["reply_kind"]) for r in replies] == [(1, "확정실패")] and "마감된 달" in replies[0]["reason"]
    assert replies[0]["outbox_state"] == "대기"
    base.FAIL["on"] = False
    # 확정권한이 없어도(기안자는 확정권한이 없다) 이 화면의 읽고쓰기 권한 + Action권한으로 한다
    r = c.post(f"{P}/actions/reconfirm", json={"rows": [link]})
    assert r.status_code == 200 and "확정했습니다" in r.json()["message"], r.text
    with db() as s:
        lk = s.get(SyApprLink, link["link_seq"])
        assert lk.link_status == code("1009", "결재완료") and lk.confirm_result == "성공" and lk.last_reply_serl == 2
    after = _rows(admin)[0]
    assert after["link_status_nm"] == "결재완료" and after["confirm_result"] == "성공"
    replies = _detail(admin, link["link_seq"])["reply"]["rows"]
    assert [(r["reply_serl"], r["reply_kind"]) for r in replies] == [(1, "확정실패"), (2, "확정성공")]
    assert replies[1]["confirmer_nm"] == "drafter님" and replies[1]["reason"] is None
    with db() as s:
        last = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04").order_by(IfOutbox.outbox_seq.desc())).first().payload)
        assert last["reply_serl"] == 2 and last["erp_user_name"] == "drafter님" and last["erp_status"] == "결재완료"
    # 같은 문서의 아직 대기인 옛 회신은 취소된다(7.10절): 1번 회신은 대기에서 취소로
    assert [r["outbox_state"] for r in replies] == ["취소", "대기"]
    # 확정실패가 아닌 건은 다시 할 수 없다
    assert c.post(f"{P}/actions/reconfirm", json={"rows": [after]}).status_code == 409


def test_reconfirm_failure_stays_failed(admin, client, setup, login_as):  # noqa: F811
    _flow(client, setup, login_as, fail=True)
    link = _rows(admin)[0]
    r = admin.post(f"{P}/actions/reconfirm", json={"rows": [link]})  # 아직 마감된 달이다
    assert r.status_code == 200 and "확정하지 못했습니다" in r.json()["message"] and "마감된 달" in r.json()["message"]
    again = _rows(admin)[0]
    assert again["link_status_nm"] == "확정실패"
    replies = _detail(admin, link["link_seq"])["reply"]["rows"]
    assert [r["reply_serl"] for r in replies] == [1, 2] and [r["reply_kind"] for r in replies] == ["확정실패", "확정실패"]
    assert admin.post(f"{P}/actions/reconfirm", json={"rows": []}).status_code == 422
    assert admin.post(f"{P}/actions/reconfirm", json={"rows": [{"link_seq": 99999}]}).status_code == 404


# 3.7 Action권한 SY.APPR.RECONFIRM: 화면 읽고쓰기 권한이 있어도 Action권한이 없으면 숨고 API는 거절한다
def test_reconfirm_needs_action_permission(admin, client, setup, login_as, db):  # noqa: F811
    c = _flow(client, setup, login_as, fail=True)
    base.FAIL["on"] = False
    link = _rows(admin)[0]
    assert [a["id"] for a in c.get(f"{P}/def").json()["def"]["actions"]] == ["reconfirm", "status"]
    with db() as s:
        act = s.scalars(select(SyAction).where(SyAction.action_cd == "SY.APPR.RECONFIRM")).one()
        s.execute(delete(SyActionAuth).where(SyActionAuth.action_seq == act.action_seq))
    assert [a["id"] for a in c.get(f"{P}/def").json()["def"]["actions"]] == ["status"]
    r = c.post(f"{P}/actions/reconfirm", json={"rows": [link]})
    assert r.status_code == 403 and "권한" in r.json()["message"]
    assert _rows(admin)[0]["link_status_nm"] == "확정실패"  # 거절된 호출은 아무것도 바꾸지 않았다


# 7.1 읽기만 있는 사람
def test_permissions(admin, client, setup, login_as, make_user):  # noqa: F811
    _flow(client, setup, login_as, fail=True)
    link = _rows(admin)[0]
    make_user("al_viewer", ["회계"])
    make_user("al_none", ["인사"])
    v = login_as("al_viewer")
    d = v.get(f"{P}/def").json()
    assert [a["id"] for a in d["def"]["actions"]] == ["status"] and not d["auth"]["can_rw"]
    assert v.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert v.post(f"{P}/actions/reconfirm", json={"rows": [link]}).status_code == 403
    assert v.post(f"{P}/actions/status", json={"rows": [link]}).status_code == 200
    n = login_as("al_none")
    assert n.get(f"{P}/def").status_code == 403 and n.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert n.post(f"{P}/actions/reconfirm", json={"rows": [link]}).status_code == 403
    assert n.post(f"{P}/actions/status", json={"rows": [link]}).status_code == 403


# 5.61 버튼 [결재상태](IF-GW-05 팝업): 그룹웨어 응답이 없으면 받은 이벤트로 그린다
def test_status_popup(admin, client, setup, login_as):  # noqa: F811
    _flow(client, setup, login_as, fail=False)
    link = _rows(admin)[0]
    r = admin.post(f"{P}/actions/status", json={"rows": [link]})
    assert r.status_code == 200, r.text
    st = r.json()["result"]
    assert st["source"] == "erp" and st["head"]["doc_no"] == "20261209-0001" and st["head"]["appr_doc_no"] == "SLP-2026-0001"
    assert st["head"]["status"] == "결재완료" and len(st["steps"]) == 5
    assert any(x["handler"] == "박원결 (대결 대결자)" for x in st["steps"])
    gw = base.appr.gw()
    assert gw.calls[-1][0] == "status" and gw.calls[-1][1]["appr_round"] == 1  # 그 회차로 IF-GW-05를 불렀다
    assert admin.post(f"{P}/actions/status", json={"rows": []}).status_code == 422


# 5.61 Jump [원천 문서]: 전자결재문서설정의 프로그램을 문서 키로 연다
def test_jump_to_source_document(admin, client, setup, login_as, db):  # noqa: F811
    _flow(client, setup, login_as, fail=False)
    link = _rows(admin)[0]
    j = admin.post(f"{P}/jump/to_source", json={"rows": [link]})
    assert j.status_code == 200, j.text
    assert j.json()["program_id"] == "FrmWTTDoc" and j.json()["key"] == {"doc_seq": setup["doc_seq"]}
    opened = admin.post("/api/v1/tt/FrmWTTDoc/query", json={"cond": {}, "key": j.json()["key"]})
    assert opened.status_code == 200 and opened.json()["head"]["doc_no"] == "20261209-0001"
    # 문서 종류의 화면이 등록되지 않았으면 열 수 없다
    with db() as s:
        s.execute(delete(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == s.get(SyApprLink, link["link_seq"]).doc_kind_seq))
    assert admin.post(f"{P}/jump/to_source", json={"rows": [link]}).status_code == 409
    assert admin.post(f"{P}/jump/to_source", json={"rows": []}).status_code == 422
    _ = pytest
