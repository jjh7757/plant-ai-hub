"""04-17 P번호대응등록 화면 (MES 04 5.25절): 정의, 조회(대응 없는 재질), 저장·삭제 규칙, 이음 다시 대조, 권한, 변경 기록."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from mes import core
from mes.modules.md.models import MdItem
from mes.modules.sy.models import SyDataChangeLog
from mes.modules.sy.seed.s120_groups import grant_except
from mes.modules.wd import wps_services as ws
from mes.modules.wd.models import WdJoint, WdPnoMap

from ..md.docs_util import mk_item
from .helpers import make_joint, make_tag, make_wps

BASE = "/api/v1/mes/wd/04-17"


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s17_edit", groups=["WELDENG"], plant="P1"), "qa": make_user("s17_qa", groups=["QAMGR"], plant="P1"),
            "view": make_user("s17_view", groups=["VIEWER"], plant="P1"), "none": make_user("s17_none", plant="P1")}


def query(c, **cond):
    r = c.post(f"{BASE}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["map"]["rows"]


def save(c, rows):
    return c.post(f"{BASE}/save", json={"head": None, "sheets": {"map": rows}})


def item_with(db, item_no: str, material: str) -> int:
    with db() as s:
        seq = mk_item(s, item_no)
        s.get(MdItem, seq).material = material
        return seq


def test_definition_and_permissions(login_as, db, users):  # 04 5.25 화면 정의, 8.1: QAMGR는 읽기만, 8.2: `WD.JOINT.EDIT`
    d = login_as("s17_edit").get(f"{BASE}/def").json()
    assert d["def"]["name"] == "P번호대응등록" and d["def"]["buttons"] == ["query", "save", "delete_row"]
    assert [f["label"] for f in d["def"]["cond"]] == ["재질", "P번호", "대응 없는 재질만"]
    assert [c["label"] for c in d["def"]["sheets"][0]["columns"] if not c.get("hidden")][:7] == ["재질", "규격 설명", "P번호", "그룹번호", "사용", "비고", "쓰는 품목 수"]
    assert login_as("s17_qa").get(f"{BASE}/def").json()["auth"]["can_rw"] is False
    assert login_as("s17_none").get(f"{BASE}/def").status_code == 403
    row = [{"_state": "A", "material": "TS-S17-X", "p_no": "1"}]
    assert save(login_as("s17_qa"), row).status_code == 403 and save(login_as("s17_view"), row).status_code == 403
    with db() as s:
        grant_except(s, "04-17", "RW", worker_seq=users["qa"].worker_seq)
    r = save(login_as("s17_qa"), row)  # 화면은 열렸어도 기능이 없다
    assert r.status_code == 403 and "WD.JOINT.EDIT" in r.json()["message"]


def test_query_seed_and_filters(login_as, db, users):  # 04 3.4 seed 5행 + 조회조건 재질·P번호, 쓰는 품목 수
    item_with(db, "T-S17-A", "SA-516 Gr.70")
    item_with(db, "T-S17-B", "SA-516 Gr.70")
    c = login_as("s17_edit")
    rows = {x["material"]: x for x in query(c)}
    assert set(rows) >= {"SA-210 Gr.A1", "SA-213 T22", "SA-106 Gr.C", "SA-516 Gr.70", "SA-105"}
    r = rows["SA-516 Gr.70"]
    assert (r["p_no"], r["group_no"], r["use_yn"]) == ("1", "2", True) and r["spec_text"] and r["item_count"] >= 2
    assert [x["material"] for x in query(c, material="T22")] == ["SA-213 T22"]
    assert {x["material"] for x in query(c, p_no="5a")} == {"SA-213 T22"} and "SA-516 Gr.70" in {x["material"] for x in query(c, p_no="1")}
    assert query(c, material="없는재질") == []


def test_only_unmapped_and_register_from_list(login_as, db, users):  # 04 5.25 조회조건 ☐대응 없는 재질만: 품목 재질 중 표에 없는 값 → 그 줄에 P번호를 넣고 저장
    item_with(db, "T-S17-U1", "TS-S17-UN")
    item_with(db, "T-S17-U2", "TS-S17-UN")
    item_with(db, "T-S17-U3", "SA-105")  # 대응이 있는 재질은 나오지 않는다
    c = login_as("s17_edit")
    rows = [x for x in query(c, only_unmapped=True)]
    un = next(x for x in rows if x["material"] == "TS-S17-UN")
    assert un["pno_seq"] is None and un["item_count"] == 2 and un["p_no"] is None and "SA-105" not in {x["material"] for x in rows}
    assert [x["material"] for x in query(c, only_unmapped=True, material="S17-UN")] == ["TS-S17-UN"]
    r = save(c, [{**un, "_state": "U", "p_no": "8", "group_no": "1", "spec_text": "시험 합금"}])
    assert r.status_code == 200, r.text
    assert "TS-S17-UN" not in {x["material"] for x in query(c, only_unmapped=True)}
    mapped = next(x for x in query(c, material="TS-S17-UN"))
    assert (mapped["p_no"], mapped["group_no"], mapped["spec_text"], mapped["item_count"]) == ("8", "1", "시험 합금", 2) and mapped["pno_seq"]
    with db() as s:
        assert ws.pno_of("TS-S17-UN", session=s)["p_no"] == "8"


def test_add_update_normalize_and_use_yn(login_as, db, users):  # 04 5.25 저장: P번호·그룹번호는 대문자, 사용 안 함이면 `pno_of`가 못 찾는다
    c = login_as("s17_edit")
    assert save(c, [{"_state": "A", "material": " TS-S17-N ", "spec_text": "시험", "p_no": "5a", "group_no": "1b", "use_yn": True}]).status_code == 200
    row = query(c, material="TS-S17-N")[0]
    assert (row["material"], row["p_no"], row["group_no"]) == ("TS-S17-N", "5A", "1B")
    assert save(c, [{**row, "_state": "U", "p_no": "1", "use_yn": False, "material": "다른이름"}]).status_code == 200  # 재질은 새 행에서만 바뀐다
    row = query(c, material="TS-S17-N")[0]
    assert row["p_no"] == "1" and row["use_yn"] is False and row["material"] == "TS-S17-N"
    with db() as s:
        assert ws.pno_of("TS-S17-N", session=s) is None
    assert save(c, [{**row, "_state": "U", "use_yn": True}]).status_code == 200
    with db() as s:
        assert ws.pno_of("TS-S17-N", session=s)["p_no"] == "1"


def test_unique_and_required_422(login_as, users):  # 재질 중복 불가(고유), 필수 재질·P번호
    c = login_as("s17_edit")
    r = save(c, [{"_state": "A", "material": "SA-105", "p_no": "1"}])
    assert r.status_code == 422 and r.json()["errors"][0] == {"block": "map", "row": 0, "field": "material", "message": "이미 있는 재질입니다: SA-105"}
    r = save(c, [{"_state": "A", "material": "TS-S17-D", "p_no": "1"}, {"_state": "A", "material": "TS-S17-D", "p_no": "2"}])
    assert r.status_code == 422 and [e["row"] for e in r.json()["errors"]] == [1]
    r = save(c, [{"_state": "A", "material": "TS-S17-E"}, {"_state": "A", "p_no": "1"}])
    assert r.status_code == 422 and {(e["row"], e["field"]) for e in r.json()["errors"]} == {(0, "p_no"), (1, "material")}
    assert query(c, material="TS-S17-D") == []


def test_delete_blocked_when_joints_use_material(login_as, db, users):  # 04 5.25 행삭제(쓰는 이음이 없을 때)
    item = item_with(db, "T-S17-DEL", "TS-S17-USED")
    with db() as s:
        s.add(WdPnoMap(material="TS-S17-USED", spec_text="", p_no="1", use_yn=True, remark=""))
        s.add(WdPnoMap(material="TS-S17-FREE", spec_text="", p_no="1", use_yn=True, remark=""))
        h = make_wps(s, "WPS-S17D")
        tag = make_tag(s, item, "MI-S17-0001")
        make_joint(s, h.rev, h.combos[0], "S17-CW-001", base_a_kind=core.code("3515", "식별표", session=s), base_a_seq=tag.tag_seq)
    c = login_as("s17_edit")
    rows = {x["material"]: x for x in query(c, material="TS-S17-")}
    r = save(c, [{**rows["TS-S17-USED"], "_state": "D"}])
    assert r.status_code == 409 and "TS-S17-USED" in r.json()["message"]
    assert save(c, [{**rows["TS-S17-FREE"], "_state": "D"}]).status_code == 200
    assert [x["material"] for x in query(c, material="TS-S17-")] == ["TS-S17-USED"]


def test_change_rechecks_unstarted_joints(login_as, db, users):  # 04 5.25 규칙 ③: 바꾸면 그 재질을 모재로 쓰는 미착수 이음을 다시 대조하고 맞지 않는 것을 목록으로
    item = item_with(db, "T-S17-RC", "TS-S17-RC")
    with db() as s:
        s.add(WdPnoMap(material="TS-S17-RC", spec_text="", p_no="1", use_yn=True, remark=""))
        only11 = make_wps(s, "WPS-S17R1", combos=[dict(p_no_a="1", p_no_b="1")])
        both = make_wps(s, "WPS-S17R2", combos=[dict(p_no_a="1", p_no_b="1"), dict(p_no_a="5A", p_no_b="1")])
        tag = make_tag(s, item, "MI-S17-0002")
        kind = core.code("3515", "식별표", session=s)
        j = {}
        j["bad"] = make_joint(s, only11.rev, only11.combos[0], "S17-RC-001", base_a_kind=kind, base_a_seq=tag.tag_seq)
        j["ok"] = make_joint(s, both.rev, both.combos[0], "S17-RC-002", base_a_kind=kind, base_a_seq=tag.tag_seq)
        j["started"] = make_joint(s, only11.rev, only11.combos[0], "S17-RC-003", status="취부", base_a_kind=kind, base_a_seq=tag.tag_seq)
        j["other"] = make_joint(s, only11.rev, only11.combos[0], "S17-RC-004", base_a_kind=kind, base_a_seq=tag.tag_seq + 999)  # 다른 모재
        ids = {k: v.joint_seq for k, v in j.items()}
    c = login_as("s17_edit")
    row = query(c, material="TS-S17-RC")[0]
    r = save(c, [{**row, "_state": "U", "p_no": "5A"}])
    assert r.status_code == 200, r.text
    assert "S17-RC-001" in r.json()["message"] and "1건" in r.json()["message"] and "S17-RC-002" not in r.json()["message"]
    with db() as s:
        assert [s.get(WdJoint, ids[k]).base_a_p_no for k in ("bad", "ok", "started", "other")] == ["5A", "5A", "1", "1"]  # 미착수만 다시 채운다
        assert s.get(WdJoint, ids["bad"]).base_b_p_no == "1"
    # 대응을 쓰지 않게 하면 대응이 없다는 이유로 목록에
    row = query(c, material="TS-S17-RC")[0]
    r = save(c, [{**row, "_state": "U", "use_yn": False}])
    assert "S17-RC-001" in r.json()["message"] and "S17-RC-002" in r.json()["message"] and "2건" in r.json()["message"]
    with db() as s:
        assert s.get(WdJoint, ids["ok"]).base_a_p_no is None
    # 바꾸지 않은 저장은 다시 대조하지 않는다(메시지에 목록 없음)
    row = query(c, material="SA-105")[0]
    assert save(c, [{**row, "_state": "U", "remark": "메모"}]).json()["message"] == "저장했습니다."


def test_pno_functions(db, users):  # 04 5.25 서비스: 재질에 쓰는 품목 수, 대응 없는 재질, 재질을 모재로 쓰는 이음 찾기
    item_with(db, "T-S17-F1", "TS-S17-FN")
    with db() as s:
        assert ws.pno_item_counts(["TS-S17-FN", "없음", ""], session=s) == {"TS-S17-FN": 1}
        assert ws.pno_item_counts([], session=s) == {}
        assert "TS-S17-FN" in {u["material"] for u in ws.pno_unmapped_materials(session=s)}
        assert ws.joints_by_base_material("TS-S17-FN", session=s) == [] and ws.joints_by_base_material("없는 재질", session=s) == []


def test_changes_are_audited(login_as, db, users):  # 04 5.25 규칙 ④: `@audited('wd_pno_map')` — 01 데이터 변경 기록
    c = login_as("s17_edit")
    assert save(c, [{"_state": "A", "material": "TS-S17-AU", "p_no": "1"}]).status_code == 200
    row = query(c, material="TS-S17-AU")[0]
    assert save(c, [{**row, "_state": "U", "p_no": "3"}]).status_code == 200
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "wd_pno_map", SyDataChangeLog.row_key == str(row["pno_seq"]))))
        assert {x.work_kind for x in logs} == {"추가", "수정"} and any('"3"' in x.changes or "3" in x.changes for x in logs)
