"""05-09 검사결과조회 (5.17절): 위 시트 공정 단위(필수 항목, 주체별 최근 판정, MES 계산 최종 판정), 아래 시트 검사(통지 순번·송신 결과), ☐ERP 송신 실패만, Jump."""

from __future__ import annotations

from mes.modules.qi import insp_services as ins
from mes.modules.qi.common import Actor

from .helpers import item_seq, make_reader, rec_scene

P = "/api/v1/mes/qi/05-09"


def test_result_query(d0118, admin, db):
    with db() as s:
        sc = rec_scene(s, "S9", n_joints=0)
        w = make_reader(s, "TQS901")
        a = Actor(who=None, user_seq=1, worker_seq=w)
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "종물",
                           "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=a, session=s)
        ins.insp_confirm(r["insp_seq"], actor=a, session=s)
        plant = sc.wos["P50"].plant_seq
    d = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}}).json()
    proc = [x for x in d["sheets"]["procs"]["rows"] if x["proc_cd"] == "P50"][0]
    assert proc["req_cnt"] == 1 and proc["final_judge"] == "합격" and "VT·자체 합격" in proc["party_judges"]
    row = [x for x in d["sheets"]["insps"]["rows"] if x["insp_seq"] == r["insp_seq"]][0]
    assert row["last_seq_no"] == 1 and row["send_state"] == "대기"
    sub = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": {"plan_seq": proc["plan_seq"], "proc_seq": proc["proc_seq"]}}).json()
    assert "procs" not in sub["sheets"] and len(sub["sheets"]["insps"]["rows"]) == 1
    assert admin.post(f"{P}/query", json={"cond": {"plant_seq": plant, "send_fail": True}}).json()["sheets"]["insps"]["rows"] == []
    j = admin.post(f"{P}/jump/to_input", json={"rows": [row]}).json()
    assert j["program_id"] == "05-06" and j["key"] == {"insp_seq": r["insp_seq"]}
