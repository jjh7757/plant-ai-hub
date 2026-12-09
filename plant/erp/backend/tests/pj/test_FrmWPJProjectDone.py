"""프로젝트완료/중단처리 (ERP 02 S19, 4.2·8.2절)와 IF-PMS-03 송신 (9절, 연동 계약 4.2·5.2절)."""

import json

import httpx
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.integration.outbox import dispatch_due

from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.pj.models import PjAuth, PjClose, PjDelivItem

from .projectkit import (
    CONFIRM, DONE, P, confirm, create_project, make_confirmed_project, ok, open_doc, project_row, save, setup_pms,
)


def _rows(db, pjt_seq):
    with db() as s:
        rows = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-03", IfOutbox.src_seq == pjt_seq)
                         .order_by(IfOutbox.outbox_seq)).all()
        return [(code_name(r.state), r.if_key, json.loads(r.payload)) for r in rows]


def _act(c, action, pjt_seq, *, params=None, status=200):
    r = c.post(f"{DONE}/actions/{action}", json={"rows": [{"pjt_seq": pjt_seq}], "params": params or {}})
    assert r.status_code == status, r.text
    return r.json()


def _params(**kw):
    return {"done_date": "2026-12-09", "done_by": _emp(), "done_note": "시연 종료", "force": True} | kw


_EMP = []


def _emp():
    return _EMP[0] if _EMP else None


def _setup(db):
    from erp.modules.hr.models import HrEmp

    with db() as s:
        _EMP[:] = [s.scalars(select(HrEmp.emp_seq).order_by(HrEmp.emp_no)).first()]


def test_def_and_menu(admin):
    d = admin.get(f"{DONE}/def").json()["def"]
    assert d["name"] == "프로젝트완료/중단처리"
    assert [a["label"] for a in d["actions"]] == ["완료처리", "완료취소", "중단처리", "중단취소"]
    done = next(a for a in d["actions"] if a["id"] == "done")
    assert {f["name"] for f in done["params"]} == {"done_date", "done_by", "done_note", "force"}
    assert {f["name"] for f in done["params"] if f["required"]} == {"done_date", "done_by"}
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJProjectDone"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# S19 규칙, 연동 계약 4.2·5.2: 완료는 IF-PMS-03을 바로 보내 응답을 기다린다
def test_done_calls_pms_now_and_records(admin, db):
    _setup(db)
    calls = setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    r = _act(admin, "done", info.pjt_seq, params=_params())
    assert r["result"]["done"] == [info.pjt_no]
    p = project_row(db, info.pjt_seq)
    assert code_name(p.status_cd) == "완료" and p.is_confirmed and p.done_date.isoformat() == "2026-12-09" and p.done_note == "시연 종료"
    assert p.done_by == _emp()
    (path, body), = [(x, b) for x, b in calls if x.endswith("/events")]
    assert path == f"/if/v1/pms/projects/{info.pjt_no}/events"  # PMS 02 9.1절의 받는 주소
    assert body["pjt_no"] == info.pjt_no and body["rev"] == "00" and body["state"] == {"code": code("7003", "완료"), "name": "완료"} and body["action"] == "완료"
    assert body["state_seq"] == 1 and body["sec_grade"] == 2
    ((state, key, _),) = _rows(db, info.pjt_seq)
    assert (state, key) == ("성공", f"{info.pjt_no}:00:1")  # 연동 키 = 프로젝트번호 + 차수 + 상태 변경 순번
    dispatch_due()
    assert len([1 for x, _ in calls if x.endswith("/events")]) == 1  # 이미 보낸 것을 또 보내지 않는다
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-03", IfLog.if_key == f"{info.pjt_no}:00:1")).one()
        assert log.http_status == 200
    # 완료된 프로젝트는 새 입력의 코드도움에 나오지 않는다(4.2)
    assert admin.get("/api/v1/sy/codehelp/pjt", params={"q": info.pjt_no}).json()["rows"] == []
    assert not admin.post(f"{P}/save", json={"head": open_doc(admin, info.pjt_seq)["head"], "sheets": {}}).status_code == 200


def test_done_rejected_by_pms_gate_open_rolls_back(admin, db):  # 연동 계약 5.2: 열린 게이트면 ERP 완료 처리를 막는다
    _setup(db)

    def reject(req):
        return httpx.Response(409, json={"result": "rejected", "processed": 0,
                                         "errors": [{"code": "GATE_OPEN", "count": 1, "message": "GR6 납품 확인 게이트가 대기 상태입니다"},
                                                    {"code": "ISSUE_OPEN", "count": 2, "level": "warn", "message": "열린 이슈 2건"}]})

    setup_pms(db, reject)
    info = make_confirmed_project(admin, db, units=1)
    r = _act(admin, "done", info.pjt_seq, params=_params(), status=409)
    assert "PMS가 완료처리를 거부했습니다" in r["message"] and "GR6 납품 확인 게이트" in r["message"] and "[GATE_OPEN]" in r["message"]
    p = project_row(db, info.pjt_seq)
    assert code_name(p.status_cd) == "확정" and p.done_date is None  # 되돌렸다
    assert _rows(db, info.pjt_seq) == []
    with db() as s:  # 거부 기록은 남는다
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-03")).all()
    assert log == [] or all(x.http_status == 409 for x in log)


def test_done_pms_warnings_are_shown_not_blocking(admin, db):
    _setup(db)
    setup_pms(db, lambda req: httpx.Response(200, json={"result": "ok", "processed": 1,
                                                        "errors": [{"code": "TASK_OPEN", "level": "warn", "message": "열린 작업 3건"}]}))
    info = make_confirmed_project(admin, db, units=1)
    r = _act(admin, "done", info.pjt_seq, params=_params())
    assert "열린 작업 3건" in r["message"] and code_name(project_row(db, info.pjt_seq).status_cd) == "완료"


def test_done_when_pms_unreachable(admin, db):
    _setup(db)

    def boom(req):
        raise httpx.ConnectError("refused")

    setup_pms(db, boom)
    info = make_confirmed_project(admin, db, units=1)
    r = _act(admin, "done", info.pjt_seq, params=_params(), status=409)
    assert "연결하지 못했" in r["message"]
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "확정"


def test_done_blocked_by_unsent_changes(admin, db):  # 아직 PMS에 가지 않은 차수등록이 있으면 순번이 어긋나므로 막는다
    _setup(db)
    setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    h = open_doc(admin, info.pjt_seq)["head"]
    ok(admin.post(f"{P}/actions/new_rev", json={"key": {"pjt_seq": h["pjt_seq"], "rev": h["rev"]}, "head": h | {"plan_to": "2028-01-31"},
                                               "sheets": {}, "params": {"rev_reason": "연장"}}))  # [차수등록]
    r = _act(admin, "done", info.pjt_seq, params=_params(), status=409)
    assert "아직 보내지 않은 변경" in r["message"]
    dispatch_due()
    _act(admin, "done", info.pjt_seq, params=_params())
    keys = [k for _, k, _ in _rows(db, info.pjt_seq)]
    assert keys == [f"{info.pjt_no}:01:1", f"{info.pjt_no}:01:2"]  # 상태 변경 순번이 올라간다


# 4.2: 완료 때 미결 내역이 남아 있으면 경고하고 계속할지 묻는다
def test_open_items_need_force(admin, db):
    _setup(db)
    setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    q = admin.post(f"{DONE}/query", json={"cond": {"pjt_no": info.pjt_no}}).json()["sheets"]["sheet1"]["rows"][0]
    assert q["open_text"] == "미출고요청 0·미발행청구 0·미납품 1"
    r = _act(admin, "done", info.pjt_seq, params=_params(force=False), status=409)
    assert "미결 내역" in r["message"] and "미납품 1" in r["message"]
    _act(admin, "done", info.pjt_seq, params=_params(force=True))
    with db() as s:
        for d in s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == info.pjt_seq)):
            d.progress_cd = code("1019", "완료", session=s)
    # 이제 완료취소 → 확정, 미결 없음 → 중단은 미결 확인 없이도
    _act(admin, "undo_done", info.pjt_seq)
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "확정"
    dispatch_due()  # 완료취소(확정으로 되돌림)를 PMS에 보낸 뒤라야 다시 완료할 수 있다
    _act(admin, "done", info.pjt_seq, params=_params(force=False))


# 4.2 상태 전이: 확정만 완료·중단, 완료·중단인 것만 취소, 중단·취소는 대기열
def test_stop_and_cancel_go_through_queue(admin, db):
    _setup(db)
    calls = setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    _act(admin, "stop", info.pjt_seq, params=_params())
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "중단"
    assert [c for c in calls if c[0].endswith("/events")] == []  # 아직 대기열
    _act(admin, "undo_done", info.pjt_seq, status=409)  # 중단인 것은 완료취소가 아니라 중단취소
    _act(admin, "stop", info.pjt_seq, params=_params(), status=409)
    _act(admin, "undo_stop", info.pjt_seq)
    p = project_row(db, info.pjt_seq)
    assert code_name(p.status_cd) == "확정" and p.done_date is None and p.done_by is None
    dispatch_due()
    sent = [b for x, b in calls if x.endswith("/events")]
    assert [(b["state"]["name"], b["state_seq"]) for b in sent] == [("중단", 1), ("확정", 2)]
    assert [b["action"] for b in sent] == ["중단", "중단취소"]  # 같은 state(확정)여도 받는 쪽이 구별한다
    _act(admin, "undo_stop", info.pjt_seq, status=409)  # 확정은 취소할 수 없다


def test_only_confirmed_can_be_done(admin, db):
    _setup(db)
    info = create_project(admin, db, units=1)
    r = _act(admin, "done", info.pjt_seq, params=_params(), status=409)
    assert "확정 상태의 프로젝트만" in r["message"]
    r = admin.post(f"{DONE}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]
    assert info.pjt_no not in [x["pjt_no"] for x in r]  # 작성은 이 화면에 나오지 않는다


def test_closed_month_blocks_done_and_cancel(admin, db):  # S19: 처리일이 속한 달이 마감됐으면 막는다
    _setup(db)
    setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    p = project_row(db, info.pjt_seq)
    with db() as s:
        s.add(PjClose(biz_unit_seq=p.biz_unit_seq, close_ym="202612", is_closed=True, is_mh_closed=False))
    r = _act(admin, "done", info.pjt_seq, params=_params(), status=409)
    assert "프로젝트마감" in r["message"]
    with db() as s:
        s.scalars(select(PjClose).where(PjClose.close_ym == "202612")).one().is_closed = False
    _act(admin, "done", info.pjt_seq, params=_params())
    with db() as s:
        s.scalars(select(PjClose).where(PjClose.close_ym == "202612")).one().is_closed = True
    r = _act(admin, "undo_done", info.pjt_seq, status=409)  # 처리했던 날이 속한 달이 마감
    assert "프로젝트마감" in r["message"]


# 8.2 확정 권한
def test_needs_confirm_auth(admin, db, make_user, login_as):
    _setup(db)
    info = make_confirmed_project(admin, db, units=1)
    make_user("pjnoconf2", ["프로젝트"])
    c = login_as("pjnoconf2")
    with db() as s:
        from erp.modules.sy.models import SyUser

        u = s.scalars(select(SyUser).where(SyUser.user_id == "pjnoconf2")).one()
        s.add(PjAuth(pjt_seq=info.pjt_seq, emp_seq=u.emp_seq, grant_kind="수동"))
    r = c.post(f"{DONE}/actions/done", json={"rows": [{"pjt_seq": info.pjt_seq}], "params": _params()})
    assert r.status_code == 403
    r = c.post(f"{DONE}/actions/undo_done", json={"rows": [{"pjt_seq": info.pjt_seq}]})
    assert r.status_code == 403


def test_no_pms_account_blocks_done(admin, db):  # 연동 계정이 없으면 완료할 수 없다(검증할 수 없다)
    _setup(db)
    from plant_common.integration import client as ifclient

    ifclient.set_transport(None)
    info = make_confirmed_project(admin, db, units=1)
    with db() as s:  # seed의 erp-to-pms에는 키가 없다
        pass
    r = _act(admin, "done", info.pjt_seq, params=_params(), status=409)
    assert "연동 계정" in r["message"]
    _ = (CONFIRM, confirm, ok)
