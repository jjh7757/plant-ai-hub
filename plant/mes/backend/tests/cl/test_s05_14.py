"""05-14 교정기록 (05 5.22절, 7.16절)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.cl.models import ClCalib, ClCalibPoint, ClGauge, ClOot
from mes.modules.sy import attach_services as att

from ..attach_help import own_attach
from .helpers import PDF, actor, err_fields, make_attach, make_calib, make_gauge

pytestmark = pytest.mark.usefixtures("d0118")

P = "/api/v1/mes/cl/05-14"


_DB = {}


def _plant_of(calib_seq):
    with _DB["db"]() as s:
        return s.get(ClGauge, s.get(ClCalib, calib_seq).gauge_seq).plant_seq


@pytest.fixture(autouse=True)
def _bind_db(db):
    _DB["db"] = db


def _users(make_user, login_as, db, make_plant):
    ins, _ = actor(make_user, login_as, db, make_plant, "tg14i", ["INSPECTOR"])
    qa, _ = actor(make_user, login_as, db, make_plant, "tg14q", ["QAMGR"])
    return ins, qa


def _gauge(db, make_plant, no="TG-K1", **kw):
    with db() as s:
        return make_gauge(s, make_plant("TP1"), no, **kw).gauge_seq


def _group(db, files=1):
    with db() as s:
        return make_attach(s, files=files)


def _head(g, **kw):
    return {"_state": "A", "gauge_seq": g, "calib_date": "2027-01-10", "lab_kind": code("5529", "외부"), "cert_no": "C-14-1",
            "judge": code("5527", "합격"), "as_found_ok": "1", **kw}


def _save(c, head, points=()):
    own_attach(c, (head or {}).get("attach_group_seq"))  # 저장하는 사람이 올린 묶음
    return c.post(f"{P}/save", json={"head": head, "sheets": {"points": list(points)}})


def _open(c, calib_seq, plant=None):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant or _plant_of(calib_seq)}, "key": {"calib_seq": calib_seq}, "from": "calibs"})
    assert r.status_code == 200, r.text
    return r.json()


def test_def(make_user, login_as, db, make_plant):  # 5.22: 버튼·조회조건·머리·시트·처리 버튼·Jump (항목명 글자 그대로)
    ins, qa = _users(make_user, login_as, db, make_plant)
    d = qa.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"] and d["attach"] is True and d["layout"]["left"] == ["calibs"]
    assert [f["label"] for f in d["cond"]] == ["공장", "교정일(부터)", "교정일(까지)", "계측기번호", "종류", "교정판정", "승인 상태"]
    labels = [f["label"] for f in d["head"]["fields"] if not f.get("hidden")]
    assert labels == ["계측기", "교정일", "차기 교정일", "교정기관구분", "교정기관명", "성적서번호", "교정 전 판정(이탈 여부)", "교정 판정", "조정 내용",
                      "입력자", "승인 상태", "승인자", "승인일시", "최종작업일시"]
    sheets = {x["id"]: x for x in d["sheets"]}
    assert [f["label"] for f in sheets["points"]["columns"] if not f.get("hidden")] == ["측정점", "기준값", "지시값", "오차", "허용 오차", "판정"]
    assert [a["label"] for a in d["actions"]] == ["승인", "반려"] and [j["label"] for j in d["jumps"]] == ["계측기등록", "계측기교정현황"]
    d_ins = ins.get(f"{P}/def").json()["def"]  # 입력은 되지만 승인·반려는 품질책임자만(8.2)
    assert d_ins["actions"] == [] and "save" in d_ins["buttons"]


def test_save_new_with_points_and_open(make_user, login_as, db, make_plant):  # 5.22 + 7.16: 측정점 오차·판정은 서버가 계산, 차기 교정일 기본값
    ins, _ = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    grp = _group(db)
    pts = [{"_state": "A", "point_text": "0 MPa", "ref_value": "0", "read_value": "0.01", "tolerance": "0.05"},
           {"_state": "A", "point_text": "5 MPa", "ref_value": "5", "read_value": "5.02", "tolerance": "0.05"}]
    r = _save(ins, _head(g, attach_group_seq=grp), pts)
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    got = _open(ins, key["calib_seq"])
    h = got["head"]
    assert h["calib_date"] == "2027-01-10" and h["due_date"] == "2027-07-09" and h["approval_state"] == "미승인"  # 압력계 6개월
    assert h["gauge_cd"] == "TG-K1" and h["gauge_nm"] and h["judge_nm"] == "합격" and h["as_found_ok"] == "1" and h["entered_by_nm"]
    rows = got["sheets"]["points"]["rows"]
    assert [x["error_value"] for x in rows] == ["0.01", "0.02"] and [x["judge_nm"] for x in rows] == ["합격", "합격"]
    with db() as s:
        assert s.get(ClCalib, key["calib_seq"]).attach_group_seq == grp  # 올려 둔 첨부 묶음이 이 기록에 붙는다


def test_save_validation_422(make_user, login_as, db, make_plant):  # 5.22 ★ 항목, 성적서 첨부, 날짜 순서
    ins, _ = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    r = _save(ins, _head(g))  # 첨부 없음
    assert r.status_code == 422 and ("head", None, "attach_group_seq") in err_fields(r)
    r = _save(ins, _head(g, attach_group_seq=_group(db, files=0)))  # 빈 묶음
    assert r.status_code == 422 and ("head", None, "attach_group_seq") in err_fields(r)
    r = _save(ins, _head(g, attach_group_seq=_group(db), cert_no=None, judge=None))
    assert r.status_code == 422 and {("head", None, "cert_no"), ("head", None, "judge")} <= err_fields(r)
    r = _save(ins, _head(g, attach_group_seq=_group(db), due_date="2027-01-01"))
    assert r.status_code == 422 and ("head", None, "due_date") in err_fields(r)
    r = _save(ins, _head(g, attach_group_seq=_group(db)),
              [{"_state": "A", "point_text": "5", "ref_value": "5", "read_value": "5.2", "tolerance": "0.05"}])  # 합격인데 측정점 불합격
    assert r.status_code == 422 and ("head", None, "judge") in err_fields(r)
    r = _save(ins, _head(g, attach_group_seq=_group(db)), [{"_state": "A", "point_text": "5", "ref_value": "5", "read_value": "5", "tolerance": "-1"}])
    assert r.status_code == 422 and ("points", 0, "tolerance") in err_fields(r)
    r = _save(ins, _head(None, attach_group_seq=_group(db)))
    assert r.status_code == 422 and ("head", None, "gauge_seq") in err_fields(r)


def test_edit_points_incrementally_and_lock_after_approval(make_user, login_as, db, make_plant):  # 시트는 바뀐 행만 온다 → 기존에 합쳐 쓴다. 승인 뒤 409
    ins, qa = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    r = _save(ins, _head(g, attach_group_seq=_group(db), judge=code("5527", "조정후합격")),
              [{"_state": "A", "point_text": f"P{i}", "ref_value": str(i), "read_value": str(i), "tolerance": "0.1"} for i in range(3)])
    seq = r.json()["key"]["calib_seq"]
    h = _open(ins, seq)["head"]
    pts = _open(ins, seq)["sheets"]["points"]["rows"]
    chg = {**h, "_state": "U", "cert_no": "C-14-NEW"}
    r = _save(ins, chg, [{**pts[1], "_state": "U", "read_value": "1.5"}, {**pts[2], "_state": "D"},
                         {"_state": "A", "point_text": "P9", "ref_value": "9", "read_value": "9", "tolerance": "0.1"}])
    assert r.status_code == 200, r.text
    got = _open(ins, seq)
    assert got["head"]["cert_no"] == "C-14-NEW"
    assert [(x["point_text"], x["judge_nm"]) for x in got["sheets"]["points"]["rows"]] == [("P0", "합격"), ("P1", "불합격"), ("P9", "합격")]
    assert qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}}).status_code == 200
    h2 = _open(ins, seq)["head"]
    assert h2["approval_state"] == "승인" and h2["approved_by_nm"]
    assert _save(ins, {**h2, "_state": "U", "cert_no": "X"}).status_code == 409  # 승인된 기록은 고칠 수 없다
    assert ins.post(f"{P}/delete", json={"key": {"calib_seq": seq}}).status_code == 409


def test_optimistic_lock(make_user, login_as, db, make_plant):
    ins, _ = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    seq = _save(ins, _head(g, attach_group_seq=_group(db))).json()["key"]["calib_seq"]
    h = _open(ins, seq)["head"]
    assert _save(ins, {**h, "_state": "U", "updated_at": "2020-01-01T00:00:00"}).status_code == 409


def test_list_filters(make_user, login_as, db, make_plant):  # 5.22 조회조건: 교정일 기간·계측기번호·종류·판정·승인 상태
    ins, qa = _users(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-L1")
        make_gauge(s, p, "TG-L2", kind="열전대")
        make_calib(s, "TG-L1", date(2027, 1, 5), cert_no="L-1")
        make_calib(s, "TG-L1", date(2027, 1, 12), cert_no="L-2", approved=False)
        make_calib(s, "TG-L2", date(2026, 12, 20), judge="조정후합격", cert_no="L-3")
    q = lambda **c: [x["cert_no"] for x in ins.post(f"{P}/query", json={"cond": {"plant_seq": p, **c}}).json()["sheets"]["calibs"]["rows"]]  # noqa: E731
    assert q() == ["L-2", "L-1", "L-3"]  # 교정일 내림차순
    assert q(calib_date_from="2027-01-01", calib_date_to="2027-01-10") == ["L-1"]
    assert q(gauge_no="L2") == ["L-3"] and q(gauge_kind=code("5525", "열전대")) == ["L-3"]
    assert q(judge=code("5527", "조정후합격")) == ["L-3"]
    assert q(approved="N") == ["L-2"] and q(approved="Y") == ["L-1", "L-3"]
    rows = ins.post(f"{P}/query", json={"cond": {"plant_seq": p}}).json()["sheets"]["calibs"]["rows"]
    assert rows[0]["approval_state"] == "미승인" and rows[0]["gauge_no"] == "TG-L1" and rows[0]["judge_nm"] == "합격"


def test_approve_updates_gauge_and_opens_oot(make_user, login_as, db, make_plant):  # 7.16: 승인 → 계측기 반영, 교정 이탈이면 영향 조사
    ins, qa = _users(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-AP", cycle=12)
        make_calib(s, "TG-AP", date(2026, 7, 1))
        from .helpers import add_use

        add_use(s, "TG-AP", date(2026, 10, 1))
        g = s.scalars(select(ClGauge).where(ClGauge.gauge_no == "TG-AP")).one().gauge_seq
    seq = _save(ins, _head(g, attach_group_seq=_group(db), as_found_ok="0", judge=code("5527", "조정후합격"), cert_no="C-AP")).json()["key"]["calib_seq"]
    r = qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}})
    assert r.status_code == 200 and "영향 조사 1건" in r.json()["message"] and r.json()["open"]["key"] == {"calib_seq": seq}
    with db() as s:
        gg = s.get(ClGauge, g)
        assert gg.cert_no == "C-AP" and gg.calib_date == date(2027, 1, 10) and gg.due_date == date(2028, 1, 9)
        o = s.scalars(select(ClOot).where(ClOot.gauge_seq == g)).one()
        assert o.trigger == "이탈" and o.period_from == date(2026, 7, 1)


def test_approve_forbidden_for_enterer_and_without_func(make_user, login_as, db, make_plant):  # 5.22 규칙 ①: 입력한 사람 아님, 기능 CL.CALIB.APPROVE
    ins, qa = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    seq = _save(qa, _head(g, attach_group_seq=_group(db))).json()["key"]["calib_seq"]  # 품질책임자가 입력
    assert qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}}).status_code == 403  # 입력한 사람은 승인 못 함
    assert ins.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}}).status_code == 403  # 검사원은 승인 기능이 없다
    assert ins.post(f"{P}/actions/reject", json={"key": {"calib_seq": seq}, "params": {"reason": "x"}}).status_code == 403
    assert ins.post(f"{P}/actions/approve", json={"key": {"calib_seq": 99999}}).status_code == 403  # 기능 권한이 먼저
    assert qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": 99999}}).status_code == 404


def test_approve_twice_409_and_needs_file(make_user, login_as, db, make_plant):
    ins, qa = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    seq = _save(ins, _head(g, attach_group_seq=_group(db))).json()["key"]["calib_seq"]
    with db() as s:
        att.attach_delete(s.get(ClCalib, seq).attach_group_seq, 1, "시험", session=s)
    r = qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}})
    assert r.status_code == 422 and "성적서" in r.json()["message"]
    with db() as s:
        att.attach_put(s.get(ClCalib, seq).attach_group_seq, [("again.pdf", PDF + b"z")], "사내", "자사", "05", "cl_calib", seq, session=s)
    assert qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}}).status_code == 200
    assert qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}}).status_code == 409


def test_reject_keeps_record_unapproved(make_user, login_as, db, make_plant):  # 5.22 [반려]
    ins, qa = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    seq = _save(ins, _head(g, attach_group_seq=_group(db))).json()["key"]["calib_seq"]
    assert qa.post(f"{P}/actions/reject", json={"key": {"calib_seq": seq}, "params": {}}).status_code == 422  # 사유 필수
    r = qa.post(f"{P}/actions/reject", json={"key": {"calib_seq": seq}, "params": {"reason": "성적서 번호 오기"}})
    assert r.status_code == 200
    h = _open(ins, seq)["head"]
    assert h["approval_state"] == "반려" and h["adjust_note"].startswith("[반려] 성적서 번호 오기")
    assert qa.post(f"{P}/actions/approve", json={"key": {"calib_seq": seq}}).status_code == 200  # 입력자가 아니면 반려 뒤에도 승인할 수 있다


def test_delete_before_approval(make_user, login_as, db, make_plant):  # 5.22 삭제(승인 전)
    ins, _ = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    seq = _save(ins, _head(g, attach_group_seq=_group(db)), [{"_state": "A", "point_text": "a", "ref_value": "1", "read_value": "1", "tolerance": "1"}]).json()["key"]["calib_seq"]
    assert ins.post(f"{P}/delete", json={"key": {"calib_seq": seq}}).status_code == 200
    with db() as s:
        assert s.get(ClCalib, seq) is None and s.scalars(select(ClCalibPoint).where(ClCalibPoint.calib_seq == seq)).first() is None
    assert ins.post(f"{P}/delete", json={"key": {"calib_seq": seq}}).status_code == 404
    assert ins.post(f"{P}/delete", json={"key": {}}).status_code == 422


def test_attach_tab_belongs_to_this_screen(make_user, login_as, db, make_plant):  # 첨부 묶음이 이 화면의 문서(cl_calib) 것인지 확인한다
    ins, _ = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    grp = _group(db)
    seq = _save(ins, _head(g, attach_group_seq=grp)).json()["key"]["calib_seq"]
    r = ins.get(f"/api/v1/mes/sy/attach/{grp}?program_id=05-14")
    assert r.status_code == 200 and len(r.json()["rows"]) == 1
    other = _group(db)  # 다른 화면용 묶음을 이 기록에 붙이려 하면 거절
    with db() as s:
        from mes.modules.sy.models import SyAttachGroup

        s.get(SyAttachGroup, other).src_table = "qi_inspector_cert"
    h = _open(ins, seq)["head"]
    assert _save(ins, {**h, "_state": "U", "attach_group_seq": other}).status_code == 422
    ro_c, _ = actor(make_user, login_as, db, make_plant, "tg14ro", ["FOREMAN"])  # 8.1 FOREMAN은 읽기 전용: 첨부 올리기 막힘
    r = ro_c.post("/api/v1/mes/sy/attach?program_id=05-14", files={"file": ("a.pdf", PDF)}, data={"group_seq": str(grp)})
    assert r.status_code == 403


def test_permissions(make_user, login_as, db, make_plant):  # 8.1: FOREMAN·WELDENG는 읽기만, 데이터 권한
    p = make_plant("TP1")
    g = _gauge(db, make_plant)
    ro, _ = actor(make_user, login_as, db, make_plant, "tg14r", ["WELDENG"])
    assert ro.post(f"{P}/query", json={"cond": {"plant_seq": p}}).status_code == 200
    assert _save(ro, _head(g, attach_group_seq=_group(db))).status_code == 403
    nobody, _ = actor(make_user, login_as, db, make_plant, "tg14n", ["WORKER"])
    assert nobody.get(f"{P}/def").status_code == 403
    rd, _ = actor(make_user, login_as, db, make_plant, "tg14d", ["INSPECTOR"], rw=(), r=("TP1",))
    assert _save(rd, _head(g, attach_group_seq=_group(db))).status_code == 403  # 쓰기 공장이 아니다
    p2 = make_plant("TP2")
    assert rd.post(f"{P}/query", json={"cond": {"plant_seq": p2}}).status_code == 403


def test_jumps(make_user, login_as, db, make_plant):  # 5.22 Jump [계측기등록](05-13)·[계측기교정현황](05-15)
    ins, _ = _users(make_user, login_as, db, make_plant)
    g = _gauge(db, make_plant)
    for jid, target in (("to_gauge", "05-13"), ("to_status", "05-15")):
        r = ins.post(f"{P}/jump/{jid}", json={"rows": [{"gauge_seq": g}]})
        assert r.status_code == 200 and r.json()["program_id"] == target and r.json()["cond"]["gauge_no"] == "TG-K1"
        assert ins.post(f"{P}/jump/{jid}", json={"rows": []}).status_code == 422
