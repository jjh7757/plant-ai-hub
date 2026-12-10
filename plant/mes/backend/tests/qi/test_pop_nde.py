"""P05-04 비파괴검사 패널 `QI_NDE`·P05-05 이음 판독 POP(5.4·5.5절, 7.7·7.8·7.10절, 9.3절 `/api/v1/pop/qi/nde`, `/nde/batches`),
8.4절: 자격 없는 판독 막음, 영상 없는 RT 판독 막음, 열린 실적 없는 촬영·판독 막음. 패널 state(can_proc_done ①②③·selection)."""

from __future__ import annotations

from plant_common.codes import code_name

from mes.modules.pp.services import PANELS
from mes.modules.qi import nde_panel as pan
from mes.modules.wd.models import WdJoint

from .helpers import item_seq, make_cert, pop_env, pop_start, rec_scene

U = "/api/v1/pop/qi/nde"
IMG = [{"name": "f.png", "data_b64": "iVBORw0KGgo="}]


def test_panel_registered(app):  # 7.10: @pop_panel('QI_NDE', '작업조건', '05')
    p = PANELS["QI_NDE"]
    assert p.slot == "작업조건" and p.owner_doc == "05"


def test_pop_nde_flow(db, monkeypatch, pop_worker, pop_login):  # 5.4·5.5·7.7: 묶음 → 촬영 → 판독 → 확정, 패널 state와 selection
    pop_env(monkeypatch, db)
    with db() as s:
        sc = rec_scene(s, "PN", n_joints=2)
        wo, rt = sc.wos["P70"].wo_seq, item_seq(s, "RT")
        joints = [j.joint_seq for j in sc.joints]
    shooter = pop_worker("TQPN01", groups=("WORKER",))
    reader = pop_worker("TQPN02", groups=("INSPECTOR",))
    pop_worker("TQPN03", groups=("INSPECTOR",))  # 자격 없는 검사원
    with db() as s:
        make_cert(s, reader, "RT", "Level II", no="TC-PN-RT")
    cs = pop_login("TQPN01")
    v = cs.get(U, params={"wo": wo}).json()
    assert v["state"]["can_save"] is True and v["state"]["can_proc_done"] is False and "QI_NDE_OPEN" in v["state"]["block_codes"]
    assert len(v["targets"]) == 2 and v["head"]["total"] == 2 and v["buttons"]["shoot"]["enabled"] is False
    r = cs.post(f"{U}/batches", json={"wo_seq": wo, "insp_item_seq": rt, "all": True, "technique": "X선 이중벽"})
    assert r.status_code == 200, r.text
    k = r.json()["head"]["insp_seq"]
    shot = {"rows": [{"joint_seq": j, "media_no": f"{n}-1", "files": IMG} for n, j in enumerate(joints, 1)]}
    assert cs.post(f"{U}/batches/{k}/shots", json=shot).json()["code"] == "no_open_result"  # 8.4 열린 실적 없음
    pop_start(db, wo, shooter, cs)
    r = cs.post(f"{U}/batches/{k}/shots", json=shot)
    assert r.status_code == 200, r.text
    assert cs.post(f"{U}/batches/{k}/reads", json={"rows": []}).json()["code"] == "forbidden"  # 촬영원은 판독 기능 없음
    # 자격 없는 검사원(8.4, 7.8)
    cx = pop_login("TQPN03")
    pop_start(db, wo, _w(db, "TQPN03"), cx)
    r = cx.post(f"{U}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[0], "judge": "합격"}]})
    assert r.status_code == 403 and r.json()["code"] == "QI_READER_NOT_QUALIFIED" and r.json()["message"].startswith("판독 자격 없음")
    cr = pop_login("TQPN02")
    pop_start(db, wo, reader, cr)
    jv = cr.get(f"{U}/joints/{joints[0]}", params={"batch": k}).json()
    assert jv["reader"]["ok"] is True and jv["row"]["media_no"] == "1-1" and len(jv["images"]) == 1
    r = cr.post(f"{U}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[0], "judge": "합격"},
                                                         {"joint_seq": joints[1], "judge": "불합격", "defect_type_cd": "DT03",
                                                          "ind_location": "3시", "ind_size_mm": "6"}]})
    assert r.status_code == 200, r.text
    r = cr.post(f"{U}/batches/{k}/confirm", json={})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["judge_name"] == "불합격" and b["open_ncr"]["targets"][0]["joint_seq"] == joints[1] and b["open_ncr"]["found_insp_seq"] == k
    with db() as s:
        assert code_name(s.get(WdJoint, joints[1]).status, session=s) == "불합격"
        st = pan.panel_state({"wo": {"wo_seq": wo}}, session=s)
        assert st["progress"] == {"done": 2, "total": 2, "label": "판정"} and st["can_proc_done"] is True
        assert st["selection"]["targets"][0]["target_no"] == sc.joints[1].joint_no and st["selection"]["insp_seq"] == k
        assert PANELS["QI_NDE"].linked_count(b["result_seq"] or 0) >= 0
    v = cr.get(U, params={"wo": wo, "joints": str(joints[0])}).json()
    assert v["state"]["selection"]["targets"][0]["joint_seq"] == joints[0] and v["ncr_ctx"]["found_insp_seq"] == k


def _w(db, emp):
    from sqlalchemy import select

    from mes.modules.md.models import MdWorker

    with db() as s:
        return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp)).one()


def test_retest_wait_blocks(db):  # 7.10 QI_NDE ②: 용접 전인 다음 차수 요구(재검사 대기)가 있으면 공정완료 불가
    from sqlalchemy import select

    from plant_common.codes import code

    from mes.modules.wd.models import WdJointNde

    from ..wd.helpers import _add_nde

    with db() as s:
        sc = rec_scene(s, "PR", n_joints=1)
        j = sc.joints[0]
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)).one()
        n.req_status = code("4509", "불합격", session=s)
        _add_nde(s, j, rev=1)
        st = pan.panel_state({"wo": {"wo_seq": sc.wos["P70"].wo_seq}}, session=s)
        assert st["can_proc_done"] is False and any(m.startswith("재검사 대기 1개(R1)") for m in st["messages"])
