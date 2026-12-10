"""05-07 비파괴검사결과 화면 (5.15절): 묶음 만들기(이음 비우면 대상 모두)·목록(불합격 있는 묶음만)·촬영·판독 저장·[묶음 확정]·[성적서]·[부적합 발행] 맥락."""

from __future__ import annotations

from plant_common.codes import code

from mes.modules.qi import nde_services as nde
from mes.modules.qi.common import Actor

from .helpers import item_seq, make_reader, rec_scene

P = "/api/v1/mes/qi/05-07"


def test_nde_screen(d0118, admin, db):
    with db() as s:
        sc = rec_scene(s, "S7", n_joints=2)
        plant, wo_no, rt = sc.wos["P70"].plant_seq, sc.wos["P70"].erp_wo_no, item_seq(s, "RT")
        reader = make_reader(s, "TQS701")
        joints = [j.joint_seq for j in sc.joints]
    head = {"wo_no": wo_no, "insp_item_seq": rt, "media_kind": code("5513", "필름"), "technique": "X선", "_state": "A"}
    r = admin.post(f"{P}/save", json={"head": head, "sheets": {"joints": []}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    d = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert len(d["sheets"]["joints"]["rows"]) == 2 and d["head"]["insp_item_cd"] == "RT"
    assert d["sheets"]["joints"]["rows"][0]["req_status_name"] == "대기"
    rows = [{"_state": "U", "joint_seq": joints[0], "repair_rev": 0, "media_no": "1-1"},
            {"_state": "U", "joint_seq": joints[1], "repair_rev": 0, "media_no": "2-1"}]
    assert admin.post(f"{P}/save", json={"head": {**d["head"], "_state": "U"}, "sheets": {"joints": rows}}).status_code == 200
    with db() as s:  # 판독은 자격 있는 검사원(관리자 계정은 작업자가 없어 처리로 직접)
        nde.nde_reads(key["insp_seq"], [{"joint_seq": joints[0], "judge": "합격"}, {"joint_seq": joints[1], "judge": "불합격", "defect_type_cd": "DT01"}],
                      actor=Actor(who=None, user_seq=1, worker_seq=reader), session=s)
    r = admin.post(f"{P}/actions/confirm", json={"key": key})
    assert r.status_code == 200, r.text
    lst = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant, "fail_only": True}}).json()["sheets"]["recs"]["rows"]
    assert [x["insp_seq"] for x in lst] == [key["insp_seq"]] and lst[0]["method_cd"] == "RT"
    r = admin.post(f"{P}/actions/ncr", json={"key": key, "rows": []})
    c = r.json()["result"]["ncr_ctx"]
    assert c["found_insp_seq"] == key["insp_seq"] and c["targets"][0]["joint_seq"] == joints[1]
    assert admin.post(f"{P}/actions/report", json={"key": key}).json()["open_url"].endswith("/print")
