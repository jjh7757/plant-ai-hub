"""05-16 검사원자격등록 (05 5.24절, 7.8절)."""

from __future__ import annotations

from datetime import date

import pytest

from plant_common.codes import code

from mes.modules.qi.models import QiInspectorCert

from ..attach_help import own_attach
from .helpers import PDF, actor, cert_row, err_fields, item_seq, make_attach, make_cert, make_cust

pytestmark = pytest.mark.usefixtures("d0118")
P = "/api/v1/mes/qi/05-16"


def _qa(make_user, login_as, db, make_plant, uid="tq16q", groups=("QAMGR",)):
    return actor(make_user, login_as, db, make_plant, uid, groups)[0]


def _iso(r):  # 시험용 행의 날짜를 JSON 문자열로
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in r.items()}


def _row(db, method="RT", level="Level II", **kw):
    with db() as s:
        return _iso(cert_row(s, method, level, **kw))


def _save(c, worker, rows, group=None):
    own_attach(c, group)  # 저장하는 사람이 올린 묶음
    return c.post(f"{P}/save", json={"head": {"worker_seq": worker, "attach_group_seq": group}, "sheets": {"cert": rows}})


def _open(c, plant, worker):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": {"worker_seq": worker}, "from": "workers"})
    assert r.status_code == 200, r.text
    return r.json()


def _group(db):
    with db() as s:
        return make_attach(s)


def test_def(make_user, login_as, db, make_plant):  # 5.24: 버튼·조회조건·머리·시트 열·처리 버튼·Jump
    c = _qa(make_user, login_as, db, make_plant)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save"] and d["attach"] is True and d["layout"]["left"] == ["workers"]
    assert [f["label"] for f in d["cond"]] == ["공장", "작업자", "소속", "방법", "레벨", "자격 상태", "만료임박"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["작업자", "사번", "성명", "소속업체"]
    cert = next(x for x in d["sheets"] if x["id"] == "cert")
    assert [f["label"] for f in cert["columns"] if not f.get("hidden")][:10] == [
        "방법", "레벨", "인증번호", "인증 근거", "발급기관", "유효 시작", "유효 끝", "근거리 시력 검사일", "다음 시력 검사일", "자격 상태"]
    assert [a["label"] for a in d["actions"]] == ["정지", "정지 해제"] and [j["label"] for j in d["jumps"]] == ["작업자등록"]
    ins = actor(make_user, login_as, db, make_plant, "tq16i", ["INSPECTOR"])[0]  # 8.1: 검사원은 R
    assert ins.get(f"{P}/def").json()["def"]["buttons"] == ["query"]


def test_save_and_open(make_user, login_as, db, make_plant, make_worker):  # 방법·레벨·시력 검사 다음 일자 기본값·상태 판정
    c = _qa(make_user, login_as, db, make_plant)
    p, w = make_plant("TP1"), make_worker("TW16A")
    r = _save(c, w, [_row(db, "RT", "Level II"), _row(db, "UT", "Level III", to=date(2027, 2, 1))], _group(db))
    assert r.status_code == 200, r.text
    got = _open(c, p, w)
    assert got["head"]["worker_no"] == "TW16A" and got["head"]["attach_group_seq"]
    rows = {x["insp_item_cd"]: x for x in got["sheets"]["cert"]["rows"]}
    assert rows["RT"]["level_nm"] == "Level II" and rows["RT"]["state_nm"] == "유효" and rows["RT"]["eye_next_date"] == "2027-12-01"
    assert rows["UT"]["state_nm"] == "만료임박"


def test_save_validation_and_attach(make_user, login_as, db, make_plant, make_worker):  # 증빙★, 겹침, 필수
    c = _qa(make_user, login_as, db, make_plant)
    w = make_worker("TW16B")
    r = _save(c, w, [_row(db)])
    assert r.status_code == 422 and ("head", None, "attach_group_seq") in err_fields(r)
    g = _group(db)
    assert _save(c, w, [_row(db)], g).status_code == 200
    r = _save(c, w, [_row(db, no="TC-2", frm=date(2026, 6, 1))])  # 이미 있는 묶음을 이어 쓰되 같은 레벨 겹침
    assert r.status_code == 422 and ("cert", 0, "valid_from") in err_fields(r)
    r = _save(c, w, [{**_row(db, "UT"), "cert_no": None}], g)
    assert r.status_code == 422 and ("cert", 0, "cert_no") in err_fields(r)
    assert c.post(f"{P}/save", json={"head": {"worker_seq": None}, "sheets": {"cert": []}}).status_code == 422


def test_update_keeps_method_and_level(make_user, login_as, db, make_plant, make_worker):
    c = _qa(make_user, login_as, db, make_plant)
    p, w = make_plant("TP1"), make_worker("TW16C")
    _save(c, w, [_row(db)], _group(db))
    row = _open(c, p, w)["sheets"]["cert"]["rows"][0]
    r = _save(c, w, [{**row, "_state": "U", "cert_no": "TC-NEW", "insp_item_seq": item_seq_of(db, "UT"), "level": code("5523", "Level III")}])
    assert r.status_code == 200, r.text
    got = _open(c, p, w)["sheets"]["cert"]["rows"][0]
    assert got["cert_no"] == "TC-NEW" and got["insp_item_cd"] == "RT" and got["level_nm"] == "Level II"


def item_seq_of(db, cd):
    with db() as s:
        return item_seq(s, cd)


def test_list_filters(make_user, login_as, db, make_plant, make_worker):  # 5.24 조회조건
    c = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    a, b = make_worker("TW16D"), make_worker("TW16E")
    with db() as s:
        cust = make_cust(s, "TCUST16")
        from mes.modules.md.models import MdWorker

        s.get(MdWorker, b).cust_seq = cust
        make_cert(s, a, "RT", "Level II")
        make_cert(s, b, "UT", "Level I", to=date(2027, 2, 1))
    q = lambda **k: [x["worker_no"] for x in c.post(f"{P}/query", json={"cond": {"plant_seq": p, **k}}).json()["sheets"]["workers"]["rows"]]  # noqa: E731
    assert q() == ["TW16D", "TW16E"] and q(org_kind="partner") == ["TW16E"] and q(org_kind="own") == ["TW16D"]
    assert q(insp_item_seq=item_seq_of(db, "UT")) == ["TW16E"] and q(level=code("5523", "Level II")) == ["TW16D"]
    assert q(soon=True) == ["TW16E"] and q(state=code("5524", "유효")) == ["TW16D"] and q(worker_seq=a) == ["TW16D"]
    rows = c.post(f"{P}/query", json={"cond": {"plant_seq": p}}).json()["sheets"]["workers"]["rows"]
    assert rows[1]["cust_nm"] and rows[1]["worst_state"] == "만료임박" and rows[0]["cert_count"] == 1


def test_stop_and_resume(make_user, login_as, db, make_plant, make_worker):  # 5.24 [정지]·[정지 해제]
    c = _qa(make_user, login_as, db, make_plant)
    p, w = make_plant("TP1"), make_worker("TW16F")
    _save(c, w, [_row(db)], _group(db))
    row = _open(c, p, w)["sheets"]["cert"]["rows"][0]
    assert c.post(f"{P}/actions/stop", json={"rows": [row], "params": {}}).status_code == 422
    assert c.post(f"{P}/actions/stop", json={"rows": [row], "params": {"reason": "심사 보류"}}).status_code == 200
    got = _open(c, p, w)["sheets"]["cert"]["rows"][0]
    assert got["state_nm"] == "정지" and got["stop_reason"] == "심사 보류"
    assert c.post(f"{P}/actions/stop", json={"rows": [row], "params": {"reason": "x"}}).status_code == 409
    assert c.post(f"{P}/actions/resume", json={"rows": [row]}).status_code == 200
    assert _open(c, p, w)["sheets"]["cert"]["rows"][0]["state_nm"] == "유효"
    assert c.post(f"{P}/actions/resume", json={"rows": [row]}).status_code == 409
    assert c.post(f"{P}/actions/resume", json={"rows": []}).status_code == 422
    assert c.post(f"{P}/actions/resume", json={"rows": [{"cert_seq": 99999}]}).status_code == 404


def test_permissions_and_scope(make_user, login_as, db, make_plant, make_worker):  # 8.1·8.2·8.3
    p, w = make_plant("TP1"), make_worker("TW16G")
    ins = actor(make_user, login_as, db, make_plant, "tq16j", ["INSPECTOR"])[0]
    assert _save(ins, w, [_row(db)], _group(db)).status_code == 403  # 화면 읽기 전용
    assert ins.post(f"{P}/actions/stop", json={"rows": []}).status_code == 403
    assert actor(make_user, login_as, db, make_plant, "tq16w", ["WORKER"])[0].get(f"{P}/def").status_code == 403
    rd = actor(make_user, login_as, db, make_plant, "tq16r", ["QAMGR"], rw=(), r=("TP1",))[0]
    assert rd.post(f"{P}/query", json={"cond": {"plant_seq": p}}).status_code == 200
    assert _save(rd, w, [_row(db)], _group(db)).status_code == 403  # 쓰기 공장이 아니다
    assert rd.post(f"{P}/query", json={"cond": {"plant_seq": make_plant("TP2")}}).status_code == 403
    assert rd.post(f"{P}/query", json={"cond": {"plant_seq": p}, "key": {"worker_seq": 99999}, "from": "workers"}).status_code == 404


def test_attach_tab_and_jump(make_user, login_as, db, make_plant, make_worker):  # 첨부 묶음이 이 화면(qi_inspector_cert)의 것, Jump 01-05
    c = _qa(make_user, login_as, db, make_plant)
    p, w = make_plant("TP1"), make_worker("TW16H")
    _save(c, w, [_row(db)], _group(db))
    g = _open(c, p, w)["head"]["attach_group_seq"]
    r = c.get(f"/api/v1/mes/sy/attach/{g}?program_id=05-16")
    assert r.status_code == 200 and len(r.json()["rows"]) == 1
    r = c.post(f"{P}/jump/to_worker", json={"rows": [{"worker_seq": w}]})
    assert r.status_code == 200 and r.json()["program_id"] == "01-05" and r.json()["cond"]["worker"] == "TW16H"
    assert c.post(f"{P}/jump/to_worker", json={"rows": []}).status_code == 422
    with db() as s:
        assert s.query(QiInspectorCert).filter_by(worker_seq=w).count() == 1
