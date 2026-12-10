"""04-03 WPS적용현황 화면 (MES 04 5.11절·7.1절): 조회조건, 개정 바꾸기, 공장 데이터 권한, 이음 이력·변경 기록."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from mes import core
from mes.modules.sy.models import SyDataChangeLog
from mes.modules.wd import wps_services as ws
from mes.modules.wd.models import WdJoint, WdJointHist, WdRepair, WdWps

from ..md.docs_util import principal
from ..wo.helpers import make_plan, make_wo, p1
from .helpers import NOW, make_joint, make_pass, make_wps

BASE = "/api/v1/mes/wd/04-03"


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s03_edit", groups=["WELDENG"], plant="P1"), "qa": make_user("s03_qa", groups=["QAMGR"], plant="P1"),
            "view": make_user("s03_view", groups=["VIEWER"], plant="P1"), "none": make_user("s03_none", plant="P1")}


@pytest.fixture()
def scene(db):
    """WPS-S03 Rev.1(유효 → 새 Rev.2가 유효가 된 뒤 폐지) 둘과 이음 여럿."""
    with db() as s:
        old = make_wps(s, "WPS-S03", rev_no="1", status="폐지", combos=[dict(thk_min_mm=Decimal("3"), thk_max_mm=Decimal("25"))])
        new = make_wps(s, wps=old.wps, rev_no="2", status="유효", pqr=old.pqr, combos=[dict(thk_min_mm=Decimal("3"), thk_max_mm=Decimal("12"))])
        plan = make_plan(s, "T-PLAN-S03", pjt_no="T-PJT-S03", unit_no="T-S03-U2")
        wo = make_wo(s, plan, "TWS03000001", "P50")
        j = {}
        j["a"] = make_joint(s, old.rev, old.combos[0], "S03-CW-001", wo=wo)  # 미착수 — 바뀐다
        j["b"] = make_joint(s, old.rev, old.combos[0], "S03-CW-002", wo=wo, status="취부")  # 취부, 패스 없음 — 바뀐다
        j["c"] = make_joint(s, old.rev, old.combos[0], "S03-CW-003", wo=wo, status="취부")  # 취부, 패스 있음 — 시작됨
        make_pass(s, j["c"])
        j["d"] = make_joint(s, old.rev, old.combos[0], "S03-CW-004", wo=wo, status="용접")  # 용접 상태 — 시작됨
        j["e"] = make_joint(s, old.rev, old.combos[0], "S03-CW-005", wo=wo, thk_mm=Decimal("20"))  # 새 개정(≤12)에 맞지 않음
        j["f"] = make_joint(s, new.rev, new.combos[0], "S03-CW-006", wo=wo)  # 이미 새 개정
        j["v"] = make_joint(s, old.rev, old.combos[0], "S03-CW-007", wo=wo, is_void=True)  # 무효는 뺀다
        j["g"] = make_joint(s, old.rev, old.combos[0], "S03-CW-008", wo=wo, status="취부")  # 취소된 패스만 있음 — 시작되지 않은 것
        make_pass(s, j["g"], status="취소")
        return {"plant": p1(s).plant_seq, "old": old.rev.wps_rev_seq, "new": new.rev.wps_rev_seq, "wps": old.wps.wps_seq, "wo": "TWS03000001",
                "j": {k: v.joint_seq for k, v in j.items()}, "no": {k: v.joint_no for k, v in j.items()}}


def q(c, scene, **cond):
    r = c.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"], **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["usage"]["rows"]


def nos(c, scene, **cond):
    return sorted(x["joint_no"] for x in q(c, scene, **cond) if x["joint_no"].startswith("S03-"))


def change(c, rows, rev="2", reason="WPS Rev.2 시행"):
    return c.post(f"{BASE}/actions/change_rev", json={"rows": rows, "params": {"new_rev_no": rev, "reason": reason}})


def test_definition_and_permissions(login_as, users):  # 04 5.11 화면 정의, 기능 권한 `WD.JOINT.EDIT`
    d = login_as("s03_edit").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "WPS적용현황" and d["head"] is None and d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["required"]
    assert [f["label"] for f in d["cond"]] == ["공장", "WPS 번호", "Rev", "프로젝트", "호기", "작업지시번호", "이음 상태", "유효가 아닌 개정을 쓰는 이음만"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == ["WPS 번호", "Rev", "개정 상태", "이음번호", "이음 상태", "차수", "품목",
                                                                                      "작업지시번호", "조합 번호", "용접 시작 여부"]
    act = d["actions"][0]
    assert act["id"] == "change_rev" and act["label"] == "개정 바꾸기" and [p["label"] for p in act["params"]] == ["새 Rev", "사유"]
    assert d["jumps"][0]["target"] == "04-10"
    assert d["actions"] and not login_as("s03_qa").get(f"{BASE}/def").json()["def"]["actions"]  # 품질책임자는 권한이 없다
    assert not login_as("s03_view").get(f"{BASE}/def").json()["def"]["actions"]
    assert login_as("s03_none").get(f"{BASE}/def").status_code == 403


def test_usage_rows(login_as, users, scene):  # 04 5.11 시트: WPS 번호·Rev·개정 상태·이음번호·이음 상태·차수·품목·작업지시번호·조합 번호·용접 시작 여부
    c = login_as("s03_edit")
    rows = {x["joint_no"]: x for x in q(c, scene) if x["joint_no"].startswith("S03-")}
    assert sorted(rows) == ["S03-CW-001", "S03-CW-002", "S03-CW-003", "S03-CW-004", "S03-CW-005", "S03-CW-006", "S03-CW-008"]  # 무효 제외
    a = rows["S03-CW-001"]
    assert (a["wps_no"], a["rev_no"], a["rev_status_nm"], a["status_nm"], a["repair_rev"], a["erp_wo_no"], a["combo_no"]) == \
        ("WPS-S03", "1", "폐지", "미착수", 0, scene["wo"], 1)
    assert a["item_no"] and a["item_nm"] and a["started"] is False
    assert [rows[k]["started"] for k in ("S03-CW-002", "S03-CW-003", "S03-CW-004", "S03-CW-008")] == [False, True, True, False]
    assert rows["S03-CW-006"]["rev_no"] == "2" and rows["S03-CW-006"]["rev_status_nm"] == "유효"


def test_cond_filters(login_as, users, scene):  # 04 5.11 조회조건: 공장★, WPS 번호, Rev, 프로젝트, 호기, 작업지시번호, 이음 상태, ☐유효가 아닌 개정만
    c = login_as("s03_edit")
    allj = nos(c, scene)
    assert len(allj) == 7 and nos(c, scene, wps_no="S03") == allj and nos(c, scene, wps_no="XYZ") == []
    assert nos(c, scene, rev_no="2") == ["S03-CW-006"] and len(nos(c, scene, rev_no="1")) == 6
    assert nos(c, scene, pjt_no="S03") == allj and nos(c, scene, pjt_no="NO") == []
    assert nos(c, scene, unit_no="S03-U2") == allj and nos(c, scene, unit_no="U9") == []
    assert nos(c, scene, erp_wo_no="TWS03") == allj and nos(c, scene, erp_wo_no="TWS99") == []
    assert nos(c, scene, joint_status=core.code("4504", "용접")) == ["S03-CW-004"]
    assert len(nos(c, scene, joint_status=core.code("4504", "취부"))) == 3
    assert nos(c, scene, not_effective=True) == [n for n in allj if n != "S03-CW-006"]  # 유효가 아닌(폐지) 개정을 쓰는 이음만


def test_plant_required_and_data_scope(login_as, make_plant, users, scene):  # 04 8.3 공장 데이터 권한 + 공장★
    c = login_as("s03_edit")
    assert c.post(f"{BASE}/query", json={"cond": {}}).status_code == 422
    other = make_plant("TP1")  # 용접관리 그룹 권한은 P1뿐이다
    assert c.post(f"{BASE}/query", json={"cond": {"plant_seq": other}}).status_code == 403
    assert login_as("s03_view").post(f"{BASE}/query", json={"cond": {"plant_seq": other}}).status_code == 200  # 읽기 전체(VIEWER)


def test_change_rev(login_as, db, users, scene):  # 04 5.11·7.1: 시작되지 않은 이음의 WPS를 새 유효 개정으로, 건너뛴 것은 이유와 함께
    c = login_as("s03_edit")
    sel = [{"joint_seq": scene["j"][k], "repair_rev": 0} for k in "abcdefgv"]
    r = change(c, sel)
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    changed = {x["joint_no"] for x in res["changed"]}
    skipped = {x["joint_no"]: x["reason"] for x in res["skipped"]}
    assert changed == {"S03-CW-001", "S03-CW-002", "S03-CW-008"}
    assert "시작되어" in skipped["S03-CW-003"] and "시작되어" in skipped["S03-CW-004"]
    assert "적용 범위 밖" in skipped["S03-CW-005"] and "이미" in skipped["S03-CW-006"] and "무효" in skipped["S03-CW-007"]
    assert r.json()["message"].startswith("3건 바꿨습니다. 5건은 건너뛰었습니다")
    with db() as s:
        a = s.get(WdJoint, scene["j"]["a"])
        assert a.wps_rev_seq == scene["new"] and a.combo_seq  # 조합도 새 개정의 것
        assert s.get(WdJoint, scene["j"]["c"]).wps_rev_seq == scene["old"] and s.get(WdJoint, scene["j"]["e"]).wps_rev_seq == scene["old"]
        h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == a.joint_seq)).one()
        assert core.code_name(h.event) == "정정" and h.src == "관리화면" and "Rev.1 → WPS-S03 Rev.2" in h.ref_text and "WPS Rev.2 시행" in h.detail
        assert h.by_user == users["edit"].user_seq and core.code_name(h.from_status) == "미착수"
        log = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "wd_joint", SyDataChangeLog.row_key == str(a.joint_seq))).one()
        assert "WPS개정바꾸기" in log.work_kind and "WPS Rev.2 시행" in log.changes
    rows = {x["joint_no"]: x for x in q(c, scene)}
    assert rows["S03-CW-001"]["rev_no"] == "2" and rows["S03-CW-001"]["rev_status_nm"] == "유효"


def test_change_rev_errors(login_as, db, users, scene):  # 422(사유·새 Rev 필수) / 403(기능 권한) / 대상 없음
    e = login_as("s03_edit")
    row = [{"joint_seq": scene["j"]["a"], "repair_rev": 0}]
    r = e.post(f"{BASE}/actions/change_rev", json={"rows": row, "params": {"new_rev_no": "2"}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params" and r.json()["errors"][0]["field"] == "reason"
    assert e.post(f"{BASE}/actions/change_rev", json={"rows": [], "params": {"new_rev_no": "2", "reason": "x"}}).status_code == 422
    assert login_as("s03_qa").post(f"{BASE}/actions/change_rev", json={"rows": row, "params": {"new_rev_no": "2", "reason": "x"}}).status_code == 403
    assert login_as("s03_view").post(f"{BASE}/actions/change_rev", json={"rows": row, "params": {"new_rev_no": "2", "reason": "x"}}).status_code == 403
    r = change(e, row, rev="9")  # 같은 WPS에 없는 Rev: 건너뜀
    assert r.json()["result"]["skipped"][0]["reason"] == "같은 WPS에 Rev.9가 없습니다." and r.json()["message"].startswith("0건")
    assert change(e, [{"joint_seq": 999999}]).status_code == 422


def test_change_rev_requires_effective_new_rev(login_as, db, users, scene):  # 04 5.11 새 Rev★(같은 WPS의 유효 개정)
    with db() as s:
        make_wps(s, wps=s.get(WdWps, scene["wps"]), rev_no="3", status="작성")
    e = login_as("s03_edit")
    r = change(e, [{"joint_seq": scene["j"]["a"], "repair_rev": 0}], rev="3")
    assert "유효 개정이 아닙니다" in r.json()["result"]["skipped"][0]["reason"]


def test_change_rev_rechecks_p_no(login_as, db, users, scene):  # 04 7.1·7.2: 새 개정의 조합으로 다시 대조해 P번호가 맞지 않으면 건너뛴다
    with db() as s:
        j = s.get(WdJoint, scene["j"]["a"])
        j.base_a_p_no, j.base_b_p_no = "5A", "5A"
    r = change(login_as("s03_edit"), [{"joint_seq": scene["j"]["a"], "repair_rev": 0}])
    sk = r.json()["result"]["skipped"][0]
    assert "P번호" in sk["reason"] and sk["joint_no"] == "S03-CW-001"


def test_open_repair_rows_and_change(login_as, db, users, scene):  # 04 5.11: 보수 차수 `대기`의 WPS도 바꾼다(시작된 보수는 못 바꾼다)
    with db() as s:
        j = s.get(WdJoint, scene["j"]["d"])
        rw = make_wo(s, make_plan(s, "T-PLAN-S03R", pjt_no="T-PJT-S03", unit_no="T-S03-U2"), "TWS03000002", "P50")
        mk = lambda joint, rev, st: WdRepair(joint_seq=joint.joint_seq, repair_rev=rev, rework_wo_seq=rw.wo_seq, status=core.code("4510", st, session=s),  # noqa: E731
                                            repair_wps_rev_seq=scene["old"], repair_combo_seq=j.combo_seq, opened_at=NOW)
        s.add(mk(j, 1, "대기"))
        started = s.get(WdJoint, scene["j"]["c"])
        s.add(mk(started, 1, "보수중"))
        s.flush()
        s.get(WdJoint, scene["j"]["a"]).status = core.code("4504", "불합격", session=s)
        s.add(mk(s.get(WdJoint, scene["j"]["a"]), 1, "대기"))
        s.add(mk(s.get(WdJoint, scene["j"]["b"]), 1, "취소"))  # 취소된 보수는 줄이 없다
    c = login_as("s03_edit")
    rows = [x for x in q(c, scene) if x["joint_no"] in ("S03-CW-004", "S03-CW-003", "S03-CW-002", "S03-CW-001")]
    by = {(x["joint_no"], x["repair_rev"]): x for x in rows}
    assert ("S03-CW-004", 1) in by and ("S03-CW-003", 1) in by and ("S03-CW-002", 1) not in by
    assert by[("S03-CW-004", 1)]["started"] is False and by[("S03-CW-003", 1)]["started"] is True and by[("S03-CW-004", 0)]["started"] is True
    r = change(c, [{"joint_seq": scene["j"]["d"], "repair_rev": 1}, {"joint_seq": scene["j"]["c"], "repair_rev": 1}])
    res = r.json()["result"]
    assert [x["joint_no"] for x in res["changed"]] == ["S03-CW-004"] and "보수 용접이 시작" in res["skipped"][0]["reason"]
    with db() as s:
        rep = s.scalars(select(WdRepair).where(WdRepair.joint_seq == scene["j"]["d"])).one()
        assert rep.repair_wps_rev_seq == scene["new"]
        assert s.get(WdJoint, scene["j"]["d"]).wps_rev_seq == scene["old"]  # 처음 용접(R0)의 WPS는 그대로
        h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == scene["j"]["d"])).one()
        assert h.repair_rev == 1
    # 불합격 이음(처음 용접은 시작됨)의 R0 줄은 바꾸지 못하고 보수 차수만 바꾼다
    r = change(c, [{"joint_seq": scene["j"]["a"], "repair_rev": 0}])
    assert r.json()["result"]["skipped"][0]["reason"].startswith("용접이 시작되어")


def test_wps_usage_service_filters_by_plant(db, scene):  # 04 5.11: 다른 공장의 이음은 나오지 않는다
    with db() as s:
        assert len(ws.wps_usage(scene["plant"], session=s)) >= 7 and ws.wps_usage(999999, session=s) == []
        assert ws.wps_rev_usage(scene["old"], session=s)  # 개정별 이음 수
        usage = {u["status_name"]: u["joint_cnt"] for u in ws.wps_rev_usage(scene["old"], session=s)}
        assert usage["취부"] == 3 and usage["미착수"] == 2 and usage["용접"] == 1


def test_jump_to_weldmap(login_as, users, scene):  # 04 5.11 Jump [이음일람표](04-10)
    c = login_as("s03_edit")
    r = c.post(f"{BASE}/jump/to_weldmap", json={"rows": [{"joint_seq": scene["j"]["a"], "erp_wo_no": scene["wo"]}]})
    assert r.status_code == 200 and r.json()["program_id"] == "04-10"
    assert r.json()["cond"]["plant_seq"] == scene["plant"] and r.json()["cond"]["erp_wo_no"] == scene["wo"] and r.json()["cond"]["plant_cd"] == "P1"
    assert c.post(f"{BASE}/jump/to_weldmap", json={"rows": []}).json()["cond"] == {}


def test_excel(login_as, users, scene):  # 규격: 엑셀은 엑셀 권한이 있어야
    r = login_as("s03_edit").get(f"{BASE}/excel", params={"plant_seq": scene["plant"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
