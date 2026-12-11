"""결재상신(IF-GW-02)·결재상태(IF-GW-05)를 파일 기반 SQLite에서 (ERP 01 7.9절, 연동 계약 6절 "기록").

실연동에서 [결재상신]이 500(`sqlite3.OperationalError: database is locked`)으로 끝났다: 연동 건을 주 세션에 쓴(flush) 뒤
`if_log`를 다른 세션에서 커밋하려다 주 세션의 쓰기 잠금에 막혔다. 메모리 DB 시험은 연결 하나를 같이 써서 보이지 않았다.
여기서는 같은 자료를 파일 DB로 옮겨 그룹웨어 응답(200·422·409·duplicate_request)마다 500 없이 끝나고 기록이 남는지 본다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfLog
from erp.modules.sy import appr
from erp.modules.sy.models import SyApprLink

from ..filedb import file_app, file_login
from .test_appr import setup  # noqa: F401  (시험 결재 문서 종류 TestDoc과 기안자)

URL = "/api/v1/sy/appr/TestDoc/{seq}/submit"


def _state(fapp):
    with fapp.state.system.database.session() as s:
        links = [(x.appr_round, x.link_status, x.gw_draft_no) for x in s.scalars(select(SyApprLink).order_by(SyApprLink.appr_round))]
        logs = [(x.if_no, x.http_status, x.agent_result, x.agent_detail)
                for x in s.scalars(select(IfLog).where(IfLog.if_no.in_(["IF-GW-02", "IF-GW-05"])).order_by(IfLog.log_seq))]
    return links, logs


def _fake(status=None, body=None) -> appr.FakeGw:
    g = appr.FakeGw()
    g.next_status, g.next_body = status, body
    appr.set_gw_client(g)
    return g


def test_submit_200_on_file_db(app, setup, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    _fake()
    c = file_login(fapp, "drafter")
    r = c.post(URL.format(seq=setup["doc_seq"]))
    assert r.status_code == 200, r.text
    links, logs = _state(fapp)
    assert [(a, b) for a, b, _ in links] == [(1, code("1009", "작성중"))] and links[0][2]
    assert [(n, h) for n, h, *_ in logs] == [("IF-GW-02", 200)]


def test_submit_422_on_file_db_leaves_no_link(app, setup, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    _fake(422, {"result": "error", "code": "본문형식", "message": "등급이(가) 없습니다."})
    c = file_login(fapp, "drafter")
    r = c.post(URL.format(seq=setup["doc_seq"]))
    assert r.status_code == 409 and "등급" in r.json()["message"], r.text
    links, logs = _state(fapp)
    assert links == []  # 422면 건을 남기지 않는다(다시 누르면 같은 회차)
    assert [(n, h, d) for n, h, _, d in logs] == [("IF-GW-02", 422, "등급이(가) 없습니다.")]
    _fake()
    assert c.post(URL.format(seq=setup["doc_seq"])).json()["result"]["appr_round"] == 1


def test_submit_409_round_closed_on_file_db_marks_expired(app, setup, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    _fake(409, {"result": "error", "code": "회차종료", "message": "그 회차는 이미 결재 문서가 되었습니다."})
    c = file_login(fapp, "drafter")
    r = c.post(URL.format(seq=setup["doc_seq"]))
    assert r.status_code == 409 and "결재 문서" in r.json()["message"], r.text
    links, logs = _state(fapp)
    assert [(a, b) for a, b, _ in links] == [(1, code("1009", "만료"))]  # 만료로 남아 다음 상신이 회차를 올린다
    assert [(n, h) for n, h, *_ in logs] == [("IF-GW-02", 409)]
    _fake()
    assert c.post(URL.format(seq=setup["doc_seq"])).json()["result"]["appr_round"] == 2


def test_submit_duplicate_request_calls_again_on_file_db(app, setup, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    g = _fake(409, {"result": "error", "code": "duplicate_request", "message": "같은 요청 ID"})
    c = file_login(fapp, "drafter")
    r = c.post(URL.format(seq=setup["doc_seq"]))
    assert r.status_code == 200, r.text
    assert len(g.calls) == 2
    links, logs = _state(fapp)
    assert [(a, b) for a, b, _ in links] == [(1, code("1009", "작성중"))]
    assert [(n, h) for n, h, *_ in logs] == [("IF-GW-02", 409), ("IF-GW-02", 200)]


def test_resubmit_failure_keeps_composing_link_on_file_db(app, setup, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    g = _fake()
    c = file_login(fapp, "drafter")
    assert c.post(URL.format(seq=setup["doc_seq"])).status_code == 200
    g.next_status, g.next_body = 503, {"message": "점검 중"}
    r = c.post(URL.format(seq=setup["doc_seq"]))
    assert r.status_code == 409 and "결재상신에 실패" in r.json()["message"], r.text
    links, logs = _state(fapp)
    assert [(a, b) for a, b, _ in links] == [(1, code("1009", "작성중"))]  # 같은 기안자의 재상신 실패는 건을 그대로 둔다
    assert [(n, h) for n, h, *_ in logs] == [("IF-GW-02", 200), ("IF-GW-02", 503)]


def test_status_logs_if_gw_05_on_file_db(app, setup, tmp_path):  # noqa: F811
    fapp = file_app(app, tmp_path)
    _fake()
    c = file_login(fapp, "drafter")
    assert c.post(URL.format(seq=setup["doc_seq"])).status_code == 200
    r = c.get(f"/api/v1/sy/appr/TestDoc/{setup['doc_seq']}/status")
    assert r.status_code == 200, r.text
    _, logs = _state(fapp)
    assert [(n, h) for n, h, *_ in logs] == [("IF-GW-02", 200), ("IF-GW-05", 404)]
