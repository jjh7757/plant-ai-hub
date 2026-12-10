"""05-06 공정검사입력 화면 (5.14절): 저장(머리·검사항목·계측기)·목록·한 건 조회·[확정]·[정정]·[정정 확정]·[취소](QI.CORRECT)·삭제(작성만)·권한·[성적서]."""

from __future__ import annotations

from plant_common.codes import code

from ..md.helpers import grant_plants
from .helpers import item_seq, make_reader, rec_scene

P = "/api/v1/mes/qi/05-06"


def _setup(db, tag):
    with db() as s:
        sc = rec_scene(s, tag, n_joints=0)
        return sc.wos["P50"].plant_seq, sc.wos["P50"].erp_wo_no, make_reader(s, f"TQS6{tag}"), item_seq(s, "VT")


def _head(wo_no, w, **kw):
    h = {"wo_no": wo_no, "insp_date": "2027-01-18", "insp_form": code("5512", "공정검사"), "mode": code("5511", "순회"), "stage": code("5510", "중물"),
         "insp_party": code("6032", "자체"), "inspector_seq": w, "act_no": 20, "_state": "A"}
    h.update(kw)
    return h


def test_save_query_confirm_correct_cancel(d0118, admin, db):
    plant, wo_no, w, vt = _setup(db, "A")
    r = admin.post(f"{P}/save", json={"head": _head(wo_no, w), "sheets": {"items": [{"_state": "A", "insp_item_seq": vt, "item_judge": code("6034", "합격")}]}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    d = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert d["head"]["insp_no"].startswith("QI-2027-") and d["head"]["act_name"] == "용접부 육안" and d["sheets"]["items"]["rows"][0]["insp_item_cd"] == "VT"
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}}).json()["sheets"]["recs"]["rows"]
    assert any(x["insp_seq"] == key["insp_seq"] for x in rows)
    r = admin.post(f"{P}/actions/confirm", json={"key": key})
    assert r.status_code == 200, r.text and "확정" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409  # 확정은 삭제 불가
    assert admin.post(f"{P}/save", json={"head": {**_head(wo_no, w), "insp_seq": key["insp_seq"], "_state": "U"}, "sheets": {}}).status_code == 409
    assert admin.post(f"{P}/actions/correct", json={"key": key, "params": {"reason": "측정값"}}).status_code == 200
    r = admin.post(f"{P}/save", json={"head": {**_head(wo_no, w), "insp_seq": key["insp_seq"], "_state": "U"},
                                      "sheets": {"items": [{"_state": "U", "insp_item_seq": vt, "item_judge": code("6034", "합격"), "note": "재측정"}]}})
    assert r.status_code == 200, r.text
    assert admin.post(f"{P}/actions/correct_confirm", json={"key": key}).status_code == 200
    d = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert d["head"]["correct_cnt"] == 1
    r = admin.post(f"{P}/actions/report", json={"key": key})
    assert r.json()["open_url"] == f"/api/v1/mes/qi/reports/{key['insp_seq']}/print"
    assert admin.post(f"{P}/actions/cancel", json={"key": key, "params": {"reason": "잘못 고름"}}).status_code == 200


def test_delete_draft_and_permission(d0118, admin, db, make_user, login_as):  # 5.14 규칙 ①: 기능 QI.INSPECT(검사원). 삭제는 작성만
    plant, wo_no, w, vt = _setup(db, "B")
    body = {"head": _head(wo_no, w), "sheets": {"items": [{"_state": "A", "insp_item_seq": vt, "item_judge": code("6034", "합격")}]}}
    key = admin.post(f"{P}/save", json=body).json()["key"]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    u = make_user("tqs6pc", ["PRODCTL"])
    grant_plants(db, u.worker_seq, rw=[plant])
    assert login_as("tqs6pc").post(f"{P}/save", json=body).status_code == 403
    q = make_user("tqs6in", ["INSPECTOR"])
    grant_plants(db, q.worker_seq, rw=[plant])
    r = login_as("tqs6in").post(f"{P}/save", json=body)
    assert r.status_code == 200, r.text
