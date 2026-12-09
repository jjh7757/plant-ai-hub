"""04 7.8 결재상태 조회 응답 `ex_answer_status`(IF-GW-05) — 순서 표와 응답 본문 표의 줄마다, 9.3절 `ex_source_of`·`ex_rounds_of`·`ex_result_of`.

ERP `sy/appr.py`의 `status`가 읽는 이름(`header.appr_doc_no`, `lines[].step·kind·name·acting_name·dept·status·handled_at·comment`, `view_url`)도 견준다.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.ap.models import ApDoc
from gw.modules.ex.models import ExDocMap
from gw.modules.ex.status import ex_rounds_of, ex_source_of
from gw.modules.ifm.models import IfLog
from tests.ifhelp import signed_get

from . import samples as sm
from .conftest import token_of
from .flow import make_submitted, peer

KIND, NO = "ApprovalReqPMS", "PUApproReq202611160002"


def get(client, **params):
    params.setdefault("doc_kind_cd", KIND)
    params.setdefault("erp_doc_no", NO)
    return signed_get(client, "/gw/approval-status", params, request_id=str(uuid.uuid4()))


# ---------------------------------------------------------------- 응답 본문 (7.8 표, 7.13 견본)


def test_788_latest_round_response_shape(client, two_rounds, db):  # 7.8 3·4·5·6 + 7.13 IF-GW-05 견본: 회차를 안 주면 결재 문서가 있는 가장 큰 회차
    b1, b2 = two_rounds
    r = get(client, req_emp_no=sm.LEE)
    assert r.status_code == 200
    b = r.json()
    assert set(b) == {"header", "lines", "view_url", "rounds", "erp_results"}
    h = b["header"]
    assert (h["doc_kind_cd"], h["doc_kind_name"], h["erp_doc_no"], h["appr_round"], h["stage"], h["appr_doc_id"], h["doc_status"]) == (
        KIND, "(PMS)구매품의", NO, 2, "결재", b2["doc_id"], "완료")
    assert h["appr_doc_no"].startswith("PPR-2026-") and h["badge"] is None and h["form_name"] == "프로젝트 구매품의서(연동)"
    assert (h["drafter_emp_no"], h["drafter_name"], h["final_approver_emp_no"], h["final_actor_emp_no"]) == (sm.LEE, "이하늘", "070002", "070002")
    assert h["submitted_at"] == "2026-11-18T09:20:11+09:00" and h["ended_at"] == "2026-11-19T10:02:15+09:00"
    assert [(x["step"], x["kind"], x["emp_no"], x["name"], x["status"]) for x in b["lines"]] == [
        (0, "기안", sm.LEE, "이하늘", "상신"), (1, "협조", sm.KIM, "김도윤", "협조"), (2, "결재", sm.NOH, "노은정", "승인"), (3, "결재", "070002", "배성훈", "전결")]
    ln = b["lines"][3]
    assert ln["comment"] == "전결합니다." and ln["acted_at"] == "2026-11-19T10:02:15+09:00" and ln["acting"] is None and ln["dept_name"] and ln["duty_name"]
    assert b["view_url"].endswith(f"/approval/docs/{b2['doc_id']}?from=erp") and "token" not in b["view_url"]
    assert b["rounds"] == [{"appr_round": 1, "appr_doc_id": b1["doc_id"], "doc_status": "반려", "last_reply_kind": None},
                           {"appr_round": 2, "appr_doc_id": b2["doc_id"], "doc_status": "완료", "last_reply_kind": "확정성공"}]
    assert b["erp_results"] == [{"reply_serl": 1, "reply_kind": "확정성공", "replied_at": "2026-11-19T10:02:41+09:00"}]


def test_788_erp_status_popup_keys(client, two_rounds):  # ERP `status`가 읽는 이름도 싣는다(설계서 7.8절 이름과 어긋나 둘 다 싣는다)
    b = get(client).json()
    for ln in b["lines"]:
        assert {"step", "kind", "name", "dept", "status", "handled_at", "comment", "acting_name"} <= set(ln)
    assert b["lines"][2]["dept"] == b["lines"][2]["dept_name"] and b["lines"][2]["handled_at"] == b["lines"][2]["acted_at"]
    assert b["header"]["appr_doc_no"] and b["view_url"]


def test_788_round_one_rejected_with_reject_comment(client, two_rounds):  # 7.8 3 + 7.13: appr_round=1이면 그 회차(반려, 노은정의 반려 의견, 배성훈 칸 종료)
    b = get(client, appr_round=1).json()
    assert b["header"]["appr_round"] == 1 and b["header"]["doc_status"] == "반려" and b["header"]["appr_doc_no"] is None
    st = {x["emp_no"]: (x["status"], x["comment"]) for x in b["lines"]}
    assert st["100009"] == ("반려", "견적 비교표가 첨부되지 않음") and st["070002"][0] == "종료"
    assert b["erp_results"] == []
    assert len(b["rounds"]) == 2


def test_788_controlled_grade_comments_withheld(client, two_rounds, db):  # 7.8 4·표 아래: 통제기술 문서의 의견은 보내지 않는다(03 doc_line_get for_erp)
    with db() as s:
        s.scalars(select(ApDoc).where(ApDoc.doc_id == two_rounds[1]["doc_id"])).one().sec_grade = code("1508", "통제기술", session=s)
    b = get(client).json()
    assert all(ln["comment"] is None for ln in b["lines"]) and b["lines"][3]["status"] == "전결"


def test_788_acting_in_lines(client, two_rounds, db):  # 7.8 lines[].acting{emp_no,name}: 대결 칸은 대결자를 함께(ERP는 acting_name으로 읽는다)
    from gw.modules.ap.models import ApLine

    with db() as s:
        ln = s.scalars(select(ApLine).where(ApLine.doc_seq == two_rounds[1]["doc_seq"], ApLine.line_no == 3)).one()
        ln.acting_yn, ln.actor_emp_no, ln.actor_name_snap = True, "140019", "조현우"
    x = get(client).json()["lines"][3]
    assert x["acting"] == {"emp_no": "140019", "name": "조현우"} and x["acting_name"] == "조현우"


def test_788_not_done_doc_badge(post, db, app, demo_client, client):  # 7.8 header.badge: 진행이면 배지(결재대기·결재진행·결재보류·협조진행중)
    peer(app)
    make_submitted(post, db, demo_client)
    h = get(client).json()["header"]
    assert h["doc_status"] == "진행" and h["badge"] == "협조진행중" and h["ended_at"] is None and h["appr_doc_no"] is None


# ---------------------------------------------------------------- 순서 표: 오류


def test_781_missing_params_422(client):  # 7.8 1: doc_kind_cd·erp_doc_no 없음 → 422 본문형식
    r = signed_get(client, "/gw/approval-status", {"doc_kind_cd": KIND}, request_id=str(uuid.uuid4()))
    assert r.status_code == 422 and r.json()["code"] == "본문형식"
    assert get(client, appr_round="x").status_code == 422


def test_782_unknown_kind_422(client):  # 7.8 2: 매핑에 없는 문서 종류 → 422 문서종류없음
    r = get(client, doc_kind_cd="NoSuchKind")
    assert r.status_code == 422 and r.json()["code"] == "문서종류없음"


def test_782_off_mapping_still_answers(two_rounds, client, db):  # 7.8 2: 사용 여부는 보지 않는다(끈 문서 종류의 옛 문서도 조회된다)
    with db() as s:
        s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == KIND)).one().use_yn = False
    assert get(client).status_code == 200


def test_783_nothing_found_404(client):  # 7.8 3: 아무것도 없으면 404 없음
    r = get(client, erp_doc_no="NOPE")
    assert r.status_code == 404 and r.json()["code"] == "없음"
    assert get(client, appr_round=9).status_code == 404


def test_783_draft_stage_when_no_doc(post, client):  # 7.8 3: 결재 문서가 없고 작성중 작성 건이 있으면 작성 건(stage 작성중, appr_doc_id null, draft_expires_at)
    assert post(sm.pur_pms()).status_code == 200
    r = get(client)
    assert r.status_code == 200
    b = r.json()
    h = b["header"]
    assert (h["stage"], h["appr_doc_id"], h["appr_round"], h["doc_status"], h["drafter_emp_no"], h["drafter_name"]) == ("작성중", None, 2, None, sm.LEE, "이하늘")
    assert h["draft_expires_at"].endswith("+09:00") and b["lines"] == [] and b["view_url"] is None and b["rounds"] == [] and b["erp_results"] == []


def test_783_draft_of_newer_round_not_used_when_doc_exists(two_rounds, client, post):  # 7.8 3: 문서가 있는 마지막 회차가 우선(작성 건은 문서가 없을 때만)
    p = sm.pur_pms()
    assert get(client).json()["header"]["stage"] == "결재" and get(client).json()["header"]["appr_round"] == 2


# ---------------------------------------------------------------- 연동 기록 (req_emp_no)


def test_788_req_emp_no_goes_to_if_log_key(two_rounds, client, db):  # 7.8 끝: req_emp_no는 판정에 쓰지 않고 연동 기록의 연동 키 `{문서 종류} {ERP 문서 번호} by {사번}`에만 남긴다
    assert get(client, req_emp_no=sm.LEE).status_code == 200
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-05").order_by(IfLog.log_seq.desc())).first()
        assert lg.if_key == f"{KIND} {NO} by {sm.LEE}" and sm.LEE in (lg.gw_detail or "")
    assert get(client).status_code == 200  # 없어도 된다


def test_788_not_logged_to_view_history(two_rounds, client, db):  # 7.8 끝: 사람의 문서 열람이 아니므로 03 ap_view_log에 남기지 않는다
    from gw.modules.ap.models import ApViewLog

    with db() as s:
        before = len(s.scalars(select(ApViewLog)).all())
    get(client, req_emp_no=sm.LEE)
    with db() as s:
        assert len(s.scalars(select(ApViewLog)).all()) == before


# ---------------------------------------------------------------- 9.3절 03이 읽는 처리


def test_93_source_of_for_linked_and_draft_docs(post, db, app, demo_client):  # 9.3절 ex_source_of: 연동 문서 {doc_kind_cd, doc_kind_name, erp_doc_no, appr_round, draft_seq, erp_title}, 임시저장(연동) 문서도 작성 건으로, 일반 문서는 None
    peer(app)
    clock.set_frozen(datetime(2026, 11, 18, 9, 12, 4))
    r = post(sm.pur_pms()).json()
    with db() as s:
        from gw.modules.ex.models import ExDraft

        d = s.scalars(select(ExDraft)).one()
        assert ex_source_of(999, session=s) is None
    c = demo_client(sm.LEE)
    o = c.post(f"/api/v1/gw/ex/compose/{r['draft_no']}/open", json={"token": token_of(r)}).json()
    want = {"doc_kind_cd": KIND, "doc_kind_name": "(PMS)구매품의", "erp_doc_no": NO, "appr_round": 2, "draft_seq": d.draft_seq,
            "erp_title": "구매품의_구매팀_PUApproReq202611160002"}
    with db() as s:
        assert ex_source_of(o["doc_seq"], session=s) == want  # 임시저장 문서
    d2 = make_submitted(post, db, demo_client, lambda: {**sm.pur_pms(), "appr_round": 3, "erp_doc_no": "PUApproReq202611160009"})
    with db() as s:
        assert ex_source_of(d2["doc_seq"], session=s)["appr_round"] == 3


def test_93_rounds_of_lists_only_rounds_with_docs(two_rounds, post, db):  # 9.3절 ex_rounds_of: 결재 문서가 있는 회차만(회차 순). 작성 건만 있는 회차는 넣지 않는다
    b1, b2 = two_rounds
    r3 = post({**sm.pur_pms(), "appr_round": 3})  # 회차 3 작성 건(문서 없음)
    with db() as s:
        out = ex_rounds_of(b2["doc_seq"], session=s)
        assert [(x["appr_round"], x["doc_seq"], x["doc_id"], x["status"]) for x in out] == [
            (1, b1["doc_seq"], b1["doc_id"], "반려"), (2, b2["doc_seq"], b2["doc_id"], "완료")]
        assert ex_rounds_of(b1["doc_seq"], session=s) == out and ex_rounds_of(99999, session=s) == []
    assert r3.status_code == 200, r3.text
