"""03 7.7 열람 이력, 5.4 문서 보기 읽기 모델(`doc_open`), 7.3 수신 확인, 7.10 `AP-DENY-BURST`, 5.6 열람이력 창, 첨부 우회 막기(8.4)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, NotFound

from gw.core import code_name
from gw.modules.ap import hooks
from gw.modules.ap.history import ap_view_history
from gw.modules.ap.models import ApActionLog, ApDoc, ApRecvMember, ApViewLog
from gw.modules.ap.view import DENY_MESSAGE, ap_attach_get, doc_open, view_path
from gw.modules.nt.models import NtItem

from .view_helpers import *  # noqa: F401,F403


def open_(s, did, emp, path="box", ip="10.0.0.7"):
    return doc_open(did, uid(s, emp), path, ip, session=s)


def vlogs(s, req_key=None):
    q = select(ApViewLog).order_by(ApViewLog.view_seq)
    return [r for r in s.scalars(q) if req_key is None or r.req_key == req_key]


def items_of(s, user_emp, needle):
    return [i for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, user_emp) and needle in i.card_json]


def test_77_view_log_written_for_open_with_path_and_relation(db):  # 7.7: 03-04를 열면 한 줄(보기, 관계, 경로 = `from` 값, 접속 IP). 같은 사람이 다시 열어도 줄마다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM)
        r = open_(s, did, JUNG, "noti")
        assert r["ok"] and r["relation"] == "결재" and r["doc_id"] == did
        open_(s, did, JUNG, "noti")  # 1분 안에 다시 열어도 합치지 않는다
        open_(s, did, KIM, None)  # `from`이 없으면 `주소직접`
        open_(s, did, KIM, "엉뚱한값")
        rows = vlogs(s, did)
        assert len(rows) == 4
        assert [(code_name(x.path), code_name(x.result), x.relation, x.deny_reason) for x in rows] == [
            ("알림", "보기", "결재", None), ("알림", "보기", "결재", None), ("주소직접", "보기", "기안자", None), ("주소직접", "보기", "기안자", None)]
        assert rows[0].client_ip == "10.0.0.7" and rows[0].doc_seq == seq and rows[0].viewer_emp_no == JUNG


def test_77_from_values_map_to_paths(db):  # 7.6 "주소를 직접 쳐서 여는 경우": from 값 → 열람경로(3506)
    assert {k: view_path(k) for k in ("box", "dash", "noti", "erp", "map", "ref", "folder")} == {
        "box": "결재함", "dash": "대시보드", "noti": "알림", "erp": "ERP결재상태", "map": "문서연동맵", "ref": "참조문서", "folder": "개인문서함"}
    assert view_path(None) == view_path("zzz") == "주소직접"


def test_77_denials_are_values_and_logged_with_reason(db):  # 7.7: 거부도 기록(사유 3508) — 예외가 아니라 값으로 돌려줘 기록이 남는다. 없는 문서는 요청한 값(req_key)만
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}])
        r1 = open_(s, did, LEE)
        r2 = open_(s, "GW20990101-999999", LEE)
        r3 = open_(s, did, NOH)
        assert r1 == {"ok": False, "reason": "관계 없음", "relation": "없음", "message": DENY_MESSAGE}
        assert r2["ok"] is False and r2["reason"] == "없는 문서"
        assert r3["reason"] == "수신 전"
        rows = vlogs(s)
        assert [(code_name(x.result), code_name(x.deny_reason), x.req_key, x.doc_seq) for x in rows] == [
            ("거부", "관계 없음", did, seq), ("거부", "없는 문서", "GW20990101-999999", None), ("거부", "수신 전", did, seq)]
        # 사용자에게 가는 응답 문구는 사유에 따라 달라지지 않는다(8.4절 한 가지 404)
        assert {r1["message"], r2["message"], r3["message"]} == {DENY_MESSAGE}


def test_77_denial_rollback_safe_flow_logs_survive_commit(db):  # 거부를 값으로 돌려주고 부른 쪽이 커밋하면 기록이 남는다(예외를 던졌다면 되돌려졌을 것)
    with clock.freeze(D_DAY):
        with db() as s:
            seq, did = general_doc(s, KIM)
        with db() as s:
            assert open_(s, did, LEE)["ok"] is False
        with db() as s:
            assert [code_name(x.deny_reason) for x in vlogs(s, did)] == ["관계 없음"]


def test_77_denial_of_draft_and_grade_logged(db):  # 거부 사유 `임시저장 문서`·`등급 자격 없음`도 기록
    with clock.freeze(D_DAY), db() as s:
        d = gen_draft(s, KIM, title="초안")
        assert open_(s, str(d["doc_seq"]), LEE)["reason"] == "임시저장 문서"
        seq, did = general_doc(s, KIM, title="통제")
        set_grade(s, did, "통제기술")
        r = open_(s, did, JUNG)
        assert (r["ok"], r["reason"], r["relation"]) == (False, "등급 자격 없음", "결재")
        last = vlogs(s)[-1]
        assert code_name(last.deny_reason) == "등급 자격 없음" and last.relation == "결재"


def test_76_deny_burst_alert_after_20_in_10_minutes(db):  # 7.6·7.10: 같은 사람의 거부가 10분 안에 20건을 넘으면 `AP-DENY-BURST`(보안감사, 한 번)
    with clock.freeze(D_DAY), db() as s:
        for i in range(20):
            open_(s, f"GW20990101-{i:06d}", LEE)
        assert items_of(s, YUN, "열람 거부 반복") == []  # 20건까지는 아니다
        open_(s, "GW20990101-000099", LEE)
        got = items_of(s, YUN, "열람 거부 반복")
        assert len(got) == 1
        for i in range(5):
            open_(s, f"GW20990102-{i:06d}", LEE)
        assert len(items_of(s, YUN, "열람 거부 반복")) == 1  # 같은 10분 칸에서는 다시 보내지 않는다
        assert items_of(s, SEO, "열람 거부 반복") == []  # 시스템관리자는 받지 않는다


def test_76_deny_burst_outside_window_not_counted(db):  # 10분 밖의 거부는 세지 않는다
    with clock.freeze(T(2027, 1, 18, 9, 0)), db() as s:
        for i in range(15):
            open_(s, f"GW20990101-{i:06d}", LEE)
    with clock.freeze(T(2027, 1, 18, 9, 30)), db() as s:
        for i in range(15):
            open_(s, f"GW20990102-{i:06d}", LEE)
        assert items_of(s, YUN, "열람 거부 반복") == []


def test_73_receive_confirm_on_open_closes_notice_and_logs(db):  # 7.3 수신 확인: 완료 문서의 수신자가 열면 `확인`, 처리 이력 `수신확인`, `AP-RECEIVE` 닫기
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}])
        finish_ = [act(s, did, "승인", e) for e in (JUNG, BAE)]
        recv = items_of(s, NOH, "(전자결재) 수신")
        assert len(recv) == 1 and recv[0].closed_at is None
        m = s.get(ApRecvMember, (seq, NOH))
        assert code_name(m.status) == "미확인"
        assert open_(s, did, NOH)["ok"]
        assert code_name(m.status) == "확인" and m.confirmed_at == D_DAY
        assert recv[0].closed_at is not None
        n_before = len([x for x in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == seq)) if code_name(x.action) == "수신확인"])
        open_(s, did, NOH)  # 다시 열어도 한 번만
        n_after = len([x for x in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == seq)) if code_name(x.action) == "수신확인"])
        assert n_before == n_after == 1
        # 수신자가 아닌 사람이 열어도(기안자) 수신 확인은 일어나지 않는다
        open_(s, did, KIM)
        assert len([1 for x in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == seq)) if code_name(x.action) == "수신확인"]) == 1


def test_73_receive_not_confirmed_when_denied_before_done(db):  # 완료 전에는 수신자가 열 수 없고(수신 전) 확인되지도 않는다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}])
        assert open_(s, did, NOH)["reason"] == "수신 전"
        assert s.get(ApRecvMember, (seq, NOH)) is None


def test_54_model_for_delegate_on_doc_c_and_lines(db, ex):  # 5.4·7.13 문서 C: 조현우가 열면 승인·전결·반려·보류 모두, 칸 "임수빈 (대결 조현우)", 처리 창 안내
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        absence_ = None
        from tests.al.helpers import absence
        from datetime import date
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="회계전표_일반전표_20270115-0012", grade="사내")
        did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        m = open_(s, did, JO)
        assert m["buttons"] == ["승인", "전결", "반려", "보류"] and m["can_final_approve"] is True
        assert m["acting_notice"]["text"].startswith("임수빈 부장(팀장)의 대결로 처리합니다 · 부재 2027-01-15 ~ 01-19")
        assert [x["head"] for x in m["lines"]] == ["기안: 상신", "결재: 결재대기"]
        assert m["lines"][1]["delegate_pending"]["text"] == "임수빈 (대결 조현우)"
        assert m["head"]["doc_no_label"] == "문서번호 : 미부여" and m["head"]["badge"] == "결재대기"
        assert m["recv"] == {"items": [], "empty": True} and m["viewers"]["empty"] is True  # `미지정`
        assert m["watermark_yn"] is False and m["watermark_text"] is None  # 사내
        mm = open_(s, did, LIM)  # 원 결재자도 같은 버튼, 대결 안내는 없다
        assert mm["buttons"] == ["승인", "전결", "반려", "보류"] and mm["acting_notice"] is None
        assert open_(s, did, HWANG)["buttons"] == ["회수"]  # 기안자: 첫 칸 처리 전
        assert open_(s, did, KANG)["ok"] is False


def test_54_buttons_by_state_a_no_final_hold_no_rehold_coop_and_recall(db, ex):  # 5.4 버튼: 전결은 can_final_approve가 참일 때만, 보류 칸은 보류 숨김, 협조 칸은 협조 확인, 회수는 첫 칸 처리 전만
    with clock.freeze(T(2026, 3, 9, 10, 0)), db() as s:
        r = erp_draft(ex, s, 1, KIM, "ERP_PJT_BGT", amount="3280000000", title="실행예산", pjt=PJT, pm=KIM)
        a = submit(s, r["doc_seq"], KIM)["doc_id"]
        assert open_(s, a, JUNG)["buttons"] == ["승인", "반려", "보류"]
        assert open_(s, a, KIM)["buttons"] == ["회수"]
        assert open_(s, a, BAE)["buttons"] == []  # 차례 전 칸에는 버튼이 없다
        act(s, a, "승인", JUNG)
        assert open_(s, a, KIM)["buttons"] == []  # 첫 칸(정민아)이 승인해 회수할 수 없다
        assert open_(s, a, LIM)["buttons"] == ["협조 확인"]  # 협조 칸의 주인
        act(s, a, "협조 확인", LIM)
        m = open_(s, a, BAE)
        assert m["buttons"] == ["승인", "반려", "보류"] and m["can_final_approve"] is False
        assert m["final_approve"]["reason"] == "전결 없는 구간"  # 7.13 문서 A
        act(s, a, "보류", BAE, "보류 사유")
        assert open_(s, a, BAE)["buttons"] == ["승인", "반려"]  # 이미 보류면 보류 단추가 숨는다
        assert open_(s, a, JUNG)["buttons"] == []


def test_54_coop_opinion_shown_as_opposed_and_stamp(db, ex):  # 5.4 결재의견: 협조 반대 의견은 `반대` 표시, 칸 도장은 `협조(반대)`
    with clock.freeze(T(2026, 11, 16, 9, 40)), db() as s:
        r = erp_draft(ex, s, 2, LEE, "ERP_PJT_PUR", amount="168300000", title="구매품의", pjt=PJT, pm=KIM, dept="D500")
        did = submit(s, r["doc_seq"], LEE)["doc_id"]
        assert open_(s, did, KIM)["buttons"] == ["협조 확인"]
        act(s, did, "협조", KIM, "일정이 맞지 않습니다", opinion="반대 의견")
        m = open_(s, did, NOH)
        assert [o["action"] for o in m["opinions"]] == ["상신", "협조"] and m["opinions"][0]["comment"] == "상신합니다. 재가 바랍니다."
        assert m["opinions"][1]["opposed"] is True and m["opinions"][1]["who"] == "김도윤 대리"
        assert m["lines"][1]["stamp"] == "협조(반대)" and m["lines"][1]["head"] == "협조: 협조"


def test_54_opinions_in_order_with_delegate_label_and_hold_twice(db, ex):  # 5.4 결재의견: 처리 순서대로(보류 뒤 재처리도 한 줄씩), 대결이면 "조현우 과장 (임수빈 부장 대결)"
    from datetime import date
    from tests.al.helpers import absence
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="전표", grade="사내")
        did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        act(s, did, "보류", JO, "계정과목 확인 바랍니다")
        act(s, did, "승인", JO, "확인했습니다")
        m = open_(s, did, HWANG)
        assert [(o["action"], o["who"], o["comment"]) for o in m["opinions"]] == [
            ("상신", "황지민 사원", "상신합니다. 재가 바랍니다."), ("보류", "조현우 과장 (임수빈 부장 대결)", "계정과목 확인 바랍니다"),
            ("승인", "조현우 과장 (임수빈 부장 대결)", "확인했습니다")]
        assert m["lines"][1]["acting"]["text"] == "대결 조현우 과장" and m["head"]["status"] == "완료"


def test_54_erp_section_only_for_linked_docs(db, ex):  # 5.4·7.12 `ERP 처리 결과`: 연동 문서만, 04 `ex_result_of`·`ex_notify_state`(등록 없으면 기본값), 일반 문서는 없음
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="전표", grade="사내")
        did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        seq = r["doc_seq"]
        m = open_(s, did, HWANG)
        assert m["erp"]["results"] == [] and m["erp"]["notify_text"] is None and m["erp"]["waiting_text"] is None  # 진행 중 · 04 등록 없음
        hooks.register_ex_hook("ex_notify_state", lambda q: {"state": "거절", "reject_reason": "이미 처리됨"})
        assert open_(s, did, HWANG)["erp"]["notify_text"] == "ERP가 이 상신을 받지 않았습니다 — 문서가 닫혔습니다"
        for st, text in (("대기", "ERP 통지 대기 (2건)"), ("실패", "ERP 통지 실패 — 시스템관리자가 확인 중입니다"),
                         ("취소", "ERP 통지 취소됨 — ERP 상태가 그룹웨어와 다릅니다")):
            hooks.register_ex_hook("ex_notify_state", lambda q, st=st: {"state": st, "pending_count": 2, "warn": True})
            assert open_(s, did, HWANG)["erp"]["notify_text"] == text
        # 04 7.6절: `대기`는 `ex.notify_warn_min`을 넘었을 때(warn)만 보인다. 실패·거절·취소는 warn과 상관없이 보인다
        for ns, shown in (({"state": "대기", "pending_count": 2, "warn": False}, None), ({"state": "대기", "pending_count": 2}, None),
                          ({"state": "실패", "warn": False}, "ERP 통지 실패 — 시스템관리자가 확인 중입니다"),
                          ({"state": "취소", "warn": False}, "ERP 통지 취소됨 — ERP 상태가 그룹웨어와 다릅니다"),
                          ({"state": "거절", "warn": False}, "ERP가 이 상신을 받지 않았습니다 — 문서가 닫혔습니다")):
            hooks.register_ex_hook("ex_notify_state", lambda q, ns=ns: ns)
            assert open_(s, did, HWANG)["erp"]["notify_text"] == shown, ns
        hooks.register_ex_hook("ex_notify_state", lambda q: {"state": "정상"})
        assert open_(s, did, HWANG)["erp"]["notify_text"] is None  # 정상이면 아무것도 보이지 않는다
        g, gid = general_doc(s, KIM)
        assert open_(s, gid, KIM)["erp"] is None  # 일반 문서에는 이 구역이 없다
    with clock.freeze(T(2027, 1, 15, 15, 0)), db() as s:
        act(s, did, "승인", LIM)
    with clock.freeze(T(2027, 1, 15, 16, 0)), db() as s:
        m = open_(s, did, HWANG)
        assert m["head"]["status"] == "완료" and m["erp"]["waiting_text"].startswith("ERP 처리 결과를 기다리는 중(완료 2027-01-15 15:00")
        hooks.register_ex_hook("ex_result_of", lambda q: [
            {"reply_serl": 1, "kind": "확정성공", "slip_no": "S1"},
            {"reply_serl": 2, "kind": "확정취소", "canceled_at": "2027-01-16 09:00", "canceled_by_name": "홍길동"}])
        e = open_(s, did, HWANG)["erp"]
        assert e["last"]["kind"] == "확정취소" and e["cancel_text"] == "ERP에서 확정취소됨 2027-01-16 09:00 홍길동"
        assert e["waiting_text"] is None


def test_54_control_grade_not_opened_without_clearance_and_body_hidden(db):  # 5.4·8.3: 통제기술 자격이 없으면 본문·의견 어느 것도 돌려주지 않는다
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, title="통제기술 문서")
        set_grade(s, did, "통제기술")
        r = open_(s, did, JUNG)
        assert r["ok"] is False and set(r) == {"ok", "reason", "relation", "message"}
        m = open_(s, did, BAE)
        assert m["ok"] and m["tools"]["print"] is False and m["watermark_yn"] is True
        assert m["watermark_text"].startswith(f"{BAE} 배성훈 2027-01-18 09:00")
        assert m["body"] is not None and m["head"]["title"] == "통제기술 문서"


def test_54_head_tools_and_body_for_drafter(db):  # 5.4 머리·도구·상신내용(본문)·결재선 작은 글씨
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, title="머리 시험", viewers=[{"emp_no": HWANG}], receivers=[{"kind": "사원", "emp_no": NOH}])
        m = open_(s, did, KIM)
        assert m["head"]["title"] == "머리 시험" and m["head"]["form_name"] == "기안서" and m["head"]["sec_grade"] == "사내"
        assert m["head"]["drafter_label"].startswith("김도윤 대리") and m["head"]["submit_comment"] == "상신합니다. 재가 바랍니다."
        assert m["tools"] == {"print": True, "history": True, "map": True, "copy": False, "folder": True}  # 복사는 끝난 문서만
        assert any(p.get("html") == "<p>본문</p>" for p in m["body"]["parts"])
        assert m["recv"]["items"] == [{"label": "노은정 차장 / 구매팀", "status": None, "note": "완료되면 전달"}]
        assert m["viewers"]["items"][0]["emp_no"] == HWANG
        assert m["row_ver"] == doc_of(s, did).row_ver
        h = open_(s, did, HWANG)  # 열람자: 열람이력 도구 없음
        assert h["tools"]["history"] is False and h["tools"]["folder"] is False and h["buttons"] == []


def test_54_recv_dept_text_after_done_with_confirmation_count(db):  # 4.4 수신 줄: 완료 뒤 이름마다 `미확인`·`확인`, 부서는 "재무팀 (3명 중 1명 확인)" 꼴
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "부서", "dept_cd": "D120"}, {"kind": "사원", "emp_no": NOH}])
        act(s, did, "승인", JUNG)
        act(s, did, "승인", BAE)
        n = s.scalars(select(ApRecvMember).where(ApRecvMember.doc_seq == seq)).all()
        dept_members = [m for m in n if m.emp_no != NOH]
        open_(s, did, JO)
        m = open_(s, did, KIM)
        texts = [i["label"] for i in m["recv"]["items"]]
        assert texts[0].endswith(f"({len(dept_members)}명 중 1명 확인)") and m["recv"]["items"][1]["status"] == "미확인"


def test_54_attachment_only_through_document_and_logged_in_history(db):  # 5.4 ④·8.4 첨부 주소로 우회 막기: 문서 판정을 거친 뒤에만 `attach_get`, 묶음 번호로 꺼내는 길이 없다
    from gw.core import attach_put
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, title="첨부 문서")
        other_seq, other_id = general_doc(s, LEE, title="남의 문서")
        g, serls = attach_put(None, [{"file_name": "a.pdf", "data": b"%PDF-1.4 x"}], "사내", "자사", "03", "ap_doc", seq, session=s)
        doc_of(s, did).attach_group_seq = g
        s.flush()
        m = open_(s, did, JUNG)
        assert [a["file_name"] for a in m["attachments"]] == ["a.pdf"]
        got = ap_attach_get(did, serls[0], uid(s, JUNG), client_ip="10.0.0.2", session=s)
        assert got["mode"] in ("내려받기", "화면보기")
        with pytest.raises(NotFound):
            ap_attach_get(did, serls[0], uid(s, LEE), session=s)  # 관계 없는 사람
        with pytest.raises(NotFound):
            ap_attach_get(other_id, serls[0], uid(s, LEE), session=s)  # 자기 문서에 남의 묶음 번호를 섞어도
        with pytest.raises(NotFound):
            ap_attach_get(other_id, serls[0], uid(s, LEE), group_seq=g, session=s)
        h = ap_view_history(did, uid(s, KIM), session=s)
        assert [(a["name"], a["file_name"], a["result"]) for a in h["attachments"]] == [("정민아", "a.pdf", got["mode"])]


def test_56_history_window_rows_and_who_may_open(db, ex):  # 5.6: 문서 열람 탭(거부 포함, IP 없음), 열 수 있는 사람은 기안자·결재·협조·처리한 대결자뿐
    with clock.freeze(D_DAY), db() as s:
        seq, did = general_doc(s, KIM, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
        open_(s, did, KIM, "box")
        open_(s, did, JUNG, "noti")
        open_(s, did, YUN, None)  # 관계 없음 → 거부
        h = ap_view_history(did, uid(s, KIM), session=s)
        assert [(v["viewer_label"], v["relation"], v["path"], v["result"], v["deny_reason"]) for v in h["views"]] == [
            ("김도윤 대리 / PM팀", "기안자", "결재함", "보기", None), ("정민아 부장 / PM팀", "결재", "알림", "보기", None),
            ("윤가영 차장 / 정보보안팀", "없음", "주소직접", "거부", "관계 없음")]
        assert all("client_ip" not in v for v in h["views"])  # 접속 IP는 이 창에 보이지 않는다
        assert ap_view_history(did, uid(s, BAE), session=s)["doc_id"] == did  # 차례 전 결재자도(원 결재자)
        for who in (HWANG, ):  # 열람자
            with pytest.raises(Forbidden):
                ap_view_history(did, uid(s, who), session=s)
        for who in (LEE, YUN, SEO, LIM):  # 볼 수 없는 사람은 문서가 있는지도 모른다
            with pytest.raises(NotFound):
                ap_view_history(did, uid(s, who), session=s)
        act(s, did, "승인", JUNG)
        act(s, did, "승인", BAE)
        with pytest.raises(Forbidden):  # 수신자
            ap_view_history(did, uid(s, NOH), session=s)


def test_56_history_for_delegate_only_after_processing(db, ex):  # 5.6·8.3: 대결자는 처리한 칸이 있을 때만 열람이력 창을 열 수 있다
    from datetime import date
    from tests.al.helpers import absence
    with clock.freeze(T(2027, 1, 15, 14, 20)), db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="전표", grade="사내")
        did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        with pytest.raises(Forbidden):
            ap_view_history(did, uid(s, JO), session=s)
        act(s, did, "승인", JO)
        assert ap_view_history(did, uid(s, JO), session=s)["doc_id"] == did
        assert ap_view_history(did, uid(s, LIM), session=s)["doc_id"] == did  # 원 결재자
