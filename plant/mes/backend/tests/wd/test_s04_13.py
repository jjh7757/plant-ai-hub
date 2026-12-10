"""04-13 보수현황 (04 5.21절, 7.11절): 시트, 조회조건(04-11 Jump의 이름 포함), [보수 WPS 바꾸기]·[한도 초과 승인]·[반려]·[보수 취소], Jump 04-11."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.wd import services as wd
from mes.modules.wd.models import WdRepair, WdWeld

from ..pp.helpers import set_env
from ..wo.helpers import make_plan, make_wo, p1
from .helpers import make_joint, make_pass, make_wps

BASE = "/api/v1/mes/wd/04-13"


@pytest.fixture()
def sc(db, make_user):
    set_env(db, "wd.repair_max", "1")
    with db() as s:
        plan = make_plan(s, "T-PLAN-S13", plant_seq=p1(s).plant_seq)
        wo = make_wo(s, plan, "TS130000001", "P50")
        rw = make_wo(s, plan, "TS130000002", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq, work_kind=code("6011", "재작업", session=s))
        w = make_wps(s, "WPS-TS13")
        w2 = make_wps(s, "WPS-TS13B")
        out = {"plant": plan.plant_seq, "wo": wo.wo_seq, "rw": rw.wo_seq, "wps2": w2.wps.wps_seq, "reps": [], "nos": []}
        for n in (1, 2):
            j = make_joint(s, w.rev, w.combos[0], f"TS13-CW-{n:03d}", wo=wo, status="불합격")
            make_pass(s, j)
            s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq)).one().status = code("4522", "완료", session=s)
            out["reps"].append(wd.joint_start_repair(j.joint_seq, 40 + n, f"NCR-TS13-{n}", rw.wo_seq, session=s)["repair_seq"])
            out["nos"].append(j.joint_no)
        # 두 번째 이음은 R1을 취소하고 R2(한도 0 초과)를 연다
        wd.joint_cancel_repair(out["reps"][1], "처리유형 바뀜", session=s)
        from mes.modules.sy.models import SyEnv

        s.scalars(select(SyEnv).where(SyEnv.env_key == "wd.repair_max")).one().env_value = "0"  # 한도는 취소 아닌 보수 수로 센다 — 한도를 0으로 내려 R2를 초과로
        s.flush()
        out["over"] = wd.joint_start_repair(s.get(WdRepair, out["reps"][1]).joint_seq, 42, "NCR-TS13-2", rw.wo_seq, session=s)["repair_seq"]
    make_user("s13_eng", groups=["WELDENG"], plant="P1")
    make_user("s13_qa", groups=["QAMGR"], plant="P1")
    make_user("s13_view", groups=["VIEWER"], plant="P1")
    return out


def q(c, sc, **cond):
    r = c.post(f"{BASE}/query", json={"cond": {"plant_seq": sc["plant"], **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["repairs"]["rows"]


def test_definition(login_as, sc):  # 5.21 버튼·조회조건
    d = login_as("s13_eng").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "보수현황" and d["cond"][0]["name"] == "plant_seq"
    assert [f["label"] for f in d["cond"]][:8] == ["공장", "프로젝트", "호기", "부적합번호", "재작업지시번호", "이음번호", "보수 상태", "한도 초과만"]
    assert [a["label"] for a in d["actions"]] == ["보수 WPS 바꾸기"] and d["jumps"][0]["target"] == "04-11"  # 기능이 있는 버튼만
    d = login_as("s13_qa").get(f"{BASE}/def").json()["def"]
    assert [a["label"] for a in d["actions"]] == ["한도 초과 승인", "반려", "보수 취소"]


def test_query(login_as, db, sc):  # 5.21 시트, 조건
    c = login_as("s13_view")
    rows = q(c, sc)
    assert [(r["joint_no"], r["repair_rev"], r["status_text"]) for r in rows] == [
        ("TS13-CW-001", 1, "보수 대기 R1"), ("TS13-CW-002", 1, "취소"), ("TS13-CW-002", 2, "보수 대기 R2")]
    r = rows[2]
    assert r["over_limit"] and r["over_text"] == "승인 대기" and r["rework_wo_no"] == "TS130000002" and r["wps_text"].startswith("WPS-TS13 Rev.1")
    assert r["reinsp_text"] == "" and r["joint_status_name"] == "불합격"  # 이 시험 이음에는 검사 요구가 없다
    assert [x["repair_rev"] for x in q(c, sc, over_only=True)] == [2]
    assert len(q(c, sc, ncr_no="NCR-TS13-1")) == 1 and len(q(c, sc, rework_wo_no="TS130000002")) == 3
    assert len(q(c, sc, erp_wo_no="TS130000001", joint_no="TS13-CW-002")) == 2  # 04-11 Jump의 조건 이름
    with db() as s:
        canceled = code("4510", "취소", session=s)
    assert len(q(c, sc, statuses=canceled)) == 1


def test_actions(login_as, sc):  # 5.21 ①②③, 기능 권한
    eng, qa = login_as("s13_eng"), login_as("s13_qa")
    r = eng.post(f"{BASE}/actions/approve_over", json={"rows": [{"repair_seq": sc["over"]}], "params": {"reason": "x"}})
    assert r.status_code == 403  # WD.REPAIR.OVER는 품질책임자
    r = qa.post(f"{BASE}/actions/approve_over", json={"rows": [{"repair_seq": sc["over"]}], "params": {"reason": "공인검사원 협의 완료"}})
    assert r.status_code == 200, r.text
    assert q(qa, sc, over_only=True)[0]["over_text"] == "승인"
    r = qa.post(f"{BASE}/actions/reject_over", json={"rows": [{"repair_seq": sc["reps"][0]}], "params": {"reason": "x"}})
    assert r.status_code == 409  # 한도 초과 보수가 아님
    r = eng.post(f"{BASE}/actions/change_wps", json={"rows": [{"repair_seq": sc["reps"][0]}], "params": {"wps_seq": sc["wps2"], "reason": "보수 WPS 지정"}})
    assert r.status_code == 200, r.text
    assert q(eng, sc, ncr_no="NCR-TS13-1")[0]["wps_text"].startswith("WPS-TS13B")
    r = qa.post(f"{BASE}/actions/cancel", json={"rows": [{"repair_seq": sc["reps"][0]}], "params": {"reason": "특채로 바뀜"}})
    assert r.status_code == 200, r.text
    assert q(qa, sc, ncr_no="NCR-TS13-1")[0]["status_text"] == "취소"


def test_cancel_refused_with_records(login_as, db, sc):  # 5.21 ③ 보수 기록이 있으면 취소 안 됨
    with db() as s:
        s.get(WdRepair, sc["reps"][0]).exc_at = s.get(WdRepair, sc["reps"][0]).opened_at
    r = login_as("s13_qa").post(f"{BASE}/actions/cancel", json={"rows": [{"repair_seq": sc["reps"][0]}], "params": {"reason": "x"}})
    assert r.status_code == 409 and r.json()["code"] == "repair_started"


def test_jump_to_joints(login_as, sc):  # Jump [이음현황조회](04-11) {plant_seq, erp_wo_no, joint_no}
    r = login_as("s13_eng").post(f"{BASE}/jump/to_joints", json={"rows": [{"repair_seq": sc["reps"][0]}]})
    assert r.status_code == 200, r.text
    c = r.json()["cond"]
    assert c["plant_seq"] == sc["plant"] and c["erp_wo_no"] == "TS130000001" and c["joint_no"] == "TS13-CW-001"


def test_change_wps_checks_rev_grade_ceiling(login_as, db, sc, make_user):  # 열람 상한을 넘는 WPS 개정은 보수에 걸 수 없다
    from mes.modules.sy.models import SyUser
    from mes.modules.sy.seed.s120_groups import add_data_auth
    from mes.modules.wd.models import WdWps, WdWpsRev

    with db() as s:
        rev = s.get(WdWpsRev, s.get(WdWps, sc["wps2"]).current_rev_seq)
        rev.sec_grade = code("1511", "통제기술", session=s)
        wseq = s.scalars(select(SyUser.worker_seq).where(SyUser.user_id == "s13_eng")).one()
        add_data_auth(s, "등급", worker_seq=wseq, max_grade="사내")
    eng = login_as("s13_eng")
    body = {"rows": [{"repair_seq": sc["reps"][0]}], "params": {"wps_seq": sc["wps2"], "reason": "보수 WPS 지정"}}
    assert eng.post(f"{BASE}/actions/change_wps", json=body).status_code == 403  # 이전에는 200
    with db() as s:
        rev = s.get(WdWpsRev, s.get(WdWps, sc["wps2"]).current_rev_seq)
        rev.sec_grade = code("1511", "사내", session=s)
    assert eng.post(f"{BASE}/actions/change_wps", json=body).status_code == 200
