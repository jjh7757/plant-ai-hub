"""04-16 이음유형등록 화면 (MES 04 5.24절): 정의, 조회(위 시트 → 아래 시트), 저장·삭제 규칙, 권한, 변경 기록."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from mes import core
from mes.modules.md.models import MdInspItem
from mes.modules.sy.seed.s120_groups import grant_except
from mes.modules.sy.models import SyDataChangeLog
from mes.modules.wd.models import WdJoint, WdJointNde, WdJointType, WdJointTypeNde

from .helpers import make_joint, make_wps

BASE = "/api/v1/mes/wd/04-16"


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s16_edit", groups=["WELDENG"], plant="P1"), "qa": make_user("s16_qa", groups=["QAMGR"], plant="P1"),
            "view": make_user("s16_view", groups=["VIEWER"], plant="P1"), "none": make_user("s16_none", plant="P1")}


@pytest.fixture()
def ref(db):
    with db() as s:
        insp = {i.insp_item_cd: i.insp_item_seq for i in s.scalars(select(MdInspItem))}
        types = {t.jt_abbr: t.jt_seq for t in s.scalars(select(WdJointType))}
        return {"insp": insp, "types": types, "after": core.code("4508", "용접뒤"), "pwht": core.code("4508", "PWHT뒤")}


def query(c, **kw):
    r = c.post(f"{BASE}/query", json={"cond": {}, **kw})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def save(c, types=None, nde=None):
    return c.post(f"{BASE}/save", json={"head": None, "sheets": {"types": types or [], "nde": nde or []}})


def test_definition_and_permissions(login_as, users):  # 04 5.24 화면 정의, 8.1: QAMGR는 읽기만, 8.2: `WD.JOINT.EDIT`
    d = login_as("s16_edit").get(f"{BASE}/def").json()
    assert d["def"]["name"] == "이음유형등록" and d["def"]["buttons"] == ["query", "save", "delete_row"]
    assert [c["label"] for c in d["def"]["sheets"][0]["columns"] if not c.get("hidden")][:6] == ["약호", "이음유형 이름", "용접 형태", "순서", "사용", "비고"]
    assert [c["label"] for c in d["def"]["sheets"][1]["columns"] if not c.get("hidden")] == ["순서", "방법", "범위(%)", "시점"]
    assert d["def"]["sheets"][0]["select_query"] is True and d["auth"]["can_rw"]
    q = login_as("s16_qa").get(f"{BASE}/def").json()  # 설정은 용접관리만 바꾼다
    assert q["auth"]["can_rw"] is False and "save" not in q["def"]["buttons"]
    assert login_as("s16_none").get(f"{BASE}/def").status_code == 403
    assert save(login_as("s16_qa"), types=[{"_state": "A", "jt_abbr": "ZZ", "jt_name": "x"}]).status_code == 403
    assert save(login_as("s16_view"), types=[{"_state": "A", "jt_abbr": "ZZ", "jt_name": "x"}]).status_code == 403


def test_function_permission_is_separate(login_as, db, users):  # 8.2 `WD.JOINT.EDIT`: 화면이 읽고쓰기여도 기능이 없으면 403
    with db() as s:
        grant_except(s, "04-16", "RW", worker_seq=users["qa"].worker_seq)  # 품질책임자에게 화면만 열어 준다(기능은 용접관리 몫)
    qa = login_as("s16_qa")
    assert qa.get(f"{BASE}/def").json()["auth"]["can_rw"] is True
    r = save(qa, types=[{"_state": "A", "jt_abbr": "ZZ", "jt_name": "x"}])
    assert r.status_code == 403 and "WD.JOINT.EDIT" in r.json()["message"]
    assert "ZZ" not in {x["jt_abbr"] for x in query(qa)["types"]["rows"]}


def test_query_seed_and_nde(login_as, users, ref):  # 04 3.3 seed 9종, 위 시트 → 아래 시트(키가 오면 아래 시트만)
    c = login_as("s16_edit")
    sh = query(c)
    rows = {x["jt_abbr"]: x for x in sh["types"]["rows"]}
    assert set(rows) >= {"CW", "TH", "EP", "NZ", "FL", "LS", "CS", "NS", "AT"} and rows["CW"]["jt_name"] == "원주 용접부" and rows["CW"]["use_yn"] is True
    assert "nde" in sh  # 첫 행의 검사 요구
    only = query(c, key={"jt_seq": ref["types"]["LS"]})
    assert set(only) == {"nde"}
    assert [(x["insp_item_cd"], float(x["extent_pct"]), x["stage_nm"]) for x in only["nde"]["rows"]] == [("RT", 100.0, "용접뒤"), ("UT", 100.0, "PWHT뒤")]
    assert only["nde"]["rows"][0]["insp_item_nm"]


def test_add_update_type(login_as, db, users, ref):  # 04 5.24 저장: 약호는 영문 대문자 2~4자·중복 불가, 소문자는 대문자로
    c = login_as("s16_edit")
    assert save(c, types=[{"_state": "A", "jt_abbr": "xy", "jt_name": "시험 이음", "weld_form": "맞대기", "sort_no": 900, "use_yn": True}]).status_code == 200
    row = next(x for x in query(c)["types"]["rows"] if x["jt_abbr"] == "XY")
    assert row["jt_name"] == "시험 이음" and row["weld_form"] == "맞대기" and row["use_yn"] is True and row["updated_by_nm"] is not None
    assert save(c, types=[{**row, "_state": "U", "jt_name": "시험 이음2", "use_yn": False}]).status_code == 200
    row = next(x for x in query(c)["types"]["rows"] if x["jt_abbr"] == "XY")
    assert row["jt_name"] == "시험 이음2" and row["use_yn"] is False
    # 쓰이지 않은 약호는 바꿀 수 있다
    assert save(c, types=[{**row, "_state": "U", "jt_abbr": "XZ"}]).status_code == 200
    assert "XZ" in {x["jt_abbr"] for x in query(c)["types"]["rows"]}


@pytest.mark.parametrize("abbr", ["A", "ABCDE", "A1", "가나", "C W"])
def test_abbr_format_422(login_as, users, abbr):  # 04 3.3·5.24 약호: 영문 대문자 2~4자
    r = save(login_as("s16_edit"), types=[{"_state": "A", "jt_abbr": abbr, "jt_name": "x"}])
    assert r.status_code == 422 and (r.json()["errors"][0]["block"], r.json()["errors"][0]["row"], r.json()["errors"][0]["field"]) == ("types", 0, "jt_abbr")


def test_abbr_unique_422(login_as, users):  # 04 5.24 약호★(중복 불가): 기존·같은 요청 안
    c = login_as("s16_edit")
    r = save(c, types=[{"_state": "A", "jt_abbr": "cw", "jt_name": "중복"}])
    assert r.status_code == 422 and "이미 있는 약호" in r.json()["errors"][0]["message"]
    r = save(c, types=[{"_state": "A", "jt_abbr": "QQ", "jt_name": "a"}, {"_state": "A", "jt_abbr": "QQ", "jt_name": "b"}])
    assert r.status_code == 422 and [e["row"] for e in r.json()["errors"]] == [1]
    assert save(c, types=[{"_state": "A", "jt_abbr": "QR", "jt_name": ""}]).status_code == 422  # 필수는 화면 틀이 거른다


def test_used_abbr_cannot_change_or_delete(login_as, db, users, ref):  # 04 5.24 규칙 ②: 이음번호에 쓰인 약호는 바꿀 수 없다, 쓰인 유형은 지울 수 없다
    with db() as s:
        h = make_wps(s, "WPS-S16")
        make_joint(s, h.rev, h.combos[0], "S16-CW-001", jt_abbr="CW")
    c = login_as("s16_edit")
    row = next(x for x in query(c)["types"]["rows"] if x["jt_abbr"] == "CW")
    r = save(c, types=[{**row, "_state": "U", "jt_abbr": "CX"}])
    assert r.status_code == 422 and r.json()["errors"][0] == {"block": "types", "row": 0, "field": "jt_abbr", "message": "이음번호에 쓰인 약호는 바꿀 수 없습니다."}
    assert save(c, types=[{**row, "_state": "U", "jt_name": "원주 용접부(개정)", "weld_form": "맞대기"}]).status_code == 200  # 이름은 바꿀 수 있다
    r = save(c, types=[{**row, "_state": "D"}])
    assert r.status_code == 409 and "CW" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(WdJointType).where(WdJointType.jt_abbr == "CW")).one().jt_name == "원주 용접부(개정)"
        assert s.scalars(select(WdJointTypeNde).where(WdJointTypeNde.jt_seq == ref["types"]["CW"])).first() is not None


def test_delete_unused_type_with_nde(login_as, db, users, ref):  # 04 5.24 행삭제(쓰인 적 없는 것만): 검사 요구도 같이 지운다
    c = login_as("s16_edit")
    assert save(c, types=[{"_state": "A", "jt_abbr": "DD", "jt_name": "지울 것"}]).status_code == 200
    seq = next(x["jt_seq"] for x in query(c)["types"]["rows"] if x["jt_abbr"] == "DD")
    assert save(c, nde=[{"_state": "A", "jt_seq": seq, "insp_item_seq": ref["insp"]["RT"], "extent_pct": "100", "stage": ref["after"]}]).status_code == 200
    assert save(c, types=[{"_state": "D", "jt_seq": seq, "jt_abbr": "DD"}]).status_code == 200
    with db() as s:
        assert s.get(WdJointType, seq) is None and s.scalars(select(WdJointTypeNde).where(WdJointTypeNde.jt_seq == seq)).first() is None


def test_nde_rows(login_as, db, users, ref):  # 04 5.24 아래 시트 [기본 검사 요구]: 방법★·범위(%)★·시점★·순서
    c = login_as("s16_edit")
    seq = ref["types"]["EP"]  # UT 100% 용접뒤 하나
    base = [x for x in query(c, key={"jt_seq": seq})["nde"]["rows"]]
    assert len(base) == 1
    r = save(c, nde=[{"_state": "A", "jt_seq": seq, "insp_item_seq": ref["insp"]["MT"], "extent_pct": "10", "stage": ref["pwht"]}])
    assert r.status_code == 200, r.text
    rows = query(c, key={"jt_seq": seq})["nde"]["rows"]
    assert [(x["insp_item_cd"], x["sort_no"], x["stage_nm"]) for x in rows] == [("UT", 1, "용접뒤"), ("MT", 2, "PWHT뒤")]  # 순서는 서버가 이어 붙인다
    assert save(c, nde=[{**rows[1], "_state": "U", "extent_pct": "50", "stage": ref["after"]}]).status_code == 200
    again = query(c, key={"jt_seq": seq})["nde"]["rows"]
    assert (float(again[1]["extent_pct"]), again[1]["stage_nm"]) == (50.0, "용접뒤")
    assert save(c, nde=[{**rows[1], "_state": "D"}]).status_code == 200 and len(query(c, key={"jt_seq": seq})["nde"]["rows"]) == 1
    # 422: 이음유형 없음, 검사항목 없음, 범위
    bad = save(c, nde=[{"_state": "A", "insp_item_seq": ref["insp"]["RT"], "extent_pct": "100", "stage": ref["after"]}])
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "jt_seq" and "먼저 이음유형을 저장" in bad.json()["errors"][0]["message"]
    bad = save(c, nde=[{"_state": "A", "jt_seq": seq, "insp_item_seq": 999999, "extent_pct": "100", "stage": ref["after"]},
                       {"_state": "A", "jt_seq": seq, "insp_item_seq": ref["insp"]["RT"], "extent_pct": "101", "stage": ref["after"]},
                       {"_state": "A", "jt_seq": seq, "insp_item_seq": ref["insp"]["RT"], "extent_pct": "0", "stage": ref["after"]}])
    assert bad.status_code == 422 and {(e["row"], e["field"]) for e in bad.json()["errors"]} == {(0, "insp_item_seq"), (1, "extent_pct"), (2, "extent_pct")}
    gone = save(c, nde=[{"_state": "U", "jt_seq": seq, "sort_no": 77, "insp_item_seq": ref["insp"]["RT"], "extent_pct": "10", "stage": ref["after"]}])
    assert gone.status_code == 422


def test_nde_change_does_not_touch_existing_joints(login_as, db, users, ref):  # 04 5.24 규칙 ③: 기본 요구를 바꿔도 이미 만든 이음의 요구는 바뀌지 않는다
    with db() as s:
        h = make_wps(s, "WPS-S16B")
        j = make_joint(s, h.rev, h.combos[0], "S16-TH-001", jt_abbr="TH")
        s.add(WdJointNde(joint_seq=j.joint_seq, repair_rev=0, insp_item_seq=ref["insp"]["PT"], extent_pct=10, stage=ref["after"],
                         req_status=core.code("4509", "대기", session=s), src_note="일람표"))
        s.flush()
        joint_seq = j.joint_seq
    c = login_as("s16_edit")
    seq = ref["types"]["TH"]
    cur = query(c, key={"jt_seq": seq})["nde"]["rows"][0]
    assert save(c, nde=[{**cur, "_state": "U", "insp_item_seq": ref["insp"]["RT"], "extent_pct": "100"}]).status_code == 200
    with db() as s:
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == joint_seq)).one()
        assert (n.insp_item_seq, float(n.extent_pct)) == (ref["insp"]["PT"], 10.0)
        t = s.scalars(select(WdJointTypeNde).where(WdJointTypeNde.jt_seq == seq)).one()
        assert t.insp_item_seq == ref["insp"]["RT"]


def test_changes_are_audited(login_as, db, users, ref):  # 04 5.24 규칙 ④: 01 데이터 변경 기록(`wd_joint_type`·`wd_joint_type_nde`)
    c = login_as("s16_edit")
    assert save(c, types=[{"_state": "A", "jt_abbr": "AU", "jt_name": "기록 시험"}]).status_code == 200
    seq = next(x["jt_seq"] for x in query(c)["types"]["rows"] if x["jt_abbr"] == "AU")
    save(c, types=[{"_state": "U", "jt_seq": seq, "jt_abbr": "AU", "jt_name": "기록 시험2", "use_yn": True}])
    save(c, nde=[{"_state": "A", "jt_seq": seq, "insp_item_seq": ref["insp"]["VT"], "extent_pct": "5", "stage": ref["after"]}])
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name.in_(["wd_joint_type", "wd_joint_type_nde"]))))
        kinds = {(x.table_name, x.work_kind) for x in logs if x.row_key.startswith(str(seq))}
        assert ("wd_joint_type", "추가") in kinds and ("wd_joint_type", "수정") in kinds and ("wd_joint_type_nde", "추가") in kinds
        assert any("기록 시험2" in x.changes for x in logs)


def test_optimistic_lock(login_as, users):  # 규격 2.2: 행의 updated_at이 다르면 409
    c = login_as("s16_edit")
    row = next(x for x in query(c)["types"]["rows"] if x["jt_abbr"] == "AT")
    r = save(c, types=[{**row, "_state": "U", "jt_name": "부착물2", "updated_at": "2020-01-01T00:00:00"}])
    assert r.status_code == 409
    assert save(c, types=[{**row, "_state": "U", "jt_name": "부착물2"}]).status_code == 200
