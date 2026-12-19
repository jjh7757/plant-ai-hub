"""01-20 도면등록 화면 (MES 01 5.20절): 도면 저장, 개정(검토 없음), 품목 연결, ERP 도면번호 가져오기, 권한."""

from __future__ import annotations

import pytest

from mes import core

from tests.md.docs_util import mk_item, pdf

BASE = "/api/v1/mes/md/01-20"


@pytest.fixture()
def users(make_user):
    return {"reg": make_user("s20_reg", groups=["PRODCTL"]), "boss": make_user("s20_boss", groups=["PRODCTL"]),
            "qa": make_user("s20_qa", groups=["QAMGR"]), "nobody": make_user("s20_none")}


@pytest.fixture()
def codes(db):
    with db() as s:
        return {"secret": core.code("1511", "대외비"), "inner": core.code("1511", "사내"), "origin": core.code("1512", "자사")}


def _upload(c, group=None, name="drawing.pdf", pages=6):
    form = {"sec_grade": "3", "data_origin": "1"}
    if group:
        form["group_seq"] = str(group)
    r = c.post("/api/v1/mes/sy/attach?program_id=01-20", data=form, files={"file": (name, pdf("조립도", pages))})
    assert r.status_code == 200, r.text
    return r.json()["group_seq"]


def _create(c, codes, items=(), no="TS-D-001", **over):
    g = _upload(c)
    head = {"_state": "A", "drawing_no": no, "title": "고압 증발기 코일 조립도", "erp_pjt_no": "HRS-260202-001",
            "rev_no": "B", "change_summary": "설계 승인본", "effective_from": "2026-09-15", "sec_grade": codes["secret"],
            "data_origin": codes["origin"], "sheet_count": 6, "attach_group_seq": g, **over}
    rows = [{"_state": "A", "item_seq": i} for i in items]
    r = c.post(f"{BASE}/save", json={"head": head, "sheets": {"items": rows}})
    return r


def _open(c, dwg_seq):
    r = c.post(f"{BASE}/query", json={"cond": {}, "key": {"dwg_seq": dwg_seq}})
    assert r.status_code == 200, r.text
    return r.json()


def test_definition_and_permissions(login_as, users):  # 01 7.1 화면 권한(8.1: PRODCTL만 쓴다), 정의
    d = login_as("s20_reg").get(f"{BASE}/def")
    body = d.json()["def"]
    assert d.status_code == 200 and body["attach"] is True
    assert {a["id"] for a in body["actions"]} == {"new_rev", "approve", "obsolete", "view", "import_erp"}
    assert [t["id"] for t in body["tabs"]] == ["rev", "items"]
    qa = login_as("s20_qa").get(f"{BASE}/def").json()  # 품질책임자는 읽기만
    assert "save" not in qa["def"]["buttons"] and {a["id"] for a in qa["def"]["actions"]} == {"view"}
    assert login_as("s20_none").get(f"{BASE}/def").status_code == 403
    assert login_as("s20_qa").post(f"{BASE}/save", json={"head": {"_state": "A"}, "sheets": {}}).status_code == 403


def test_create_drawing_with_first_rev_and_items(login_as, users, codes, db):  # 01 5.20·6.7 도면 + 첫 개정(Rev는 설계가 정한 값) + 품목 연결
    with db() as s:
        i1, i2 = mk_item(s, "TS-HPEV-01", "대외비"), mk_item(s, "TS-HPEV-02", "대외비")
    c = login_as("s20_reg")
    r = _create(c, codes, [i1, i2])
    assert r.status_code == 200, r.text
    dwg_seq = r.json()["key"]["dwg_seq"]
    o = _open(c, dwg_seq)
    h = o["head"]
    assert h["drawing_no"] == "TS-D-001" and h["rev_no"] == "B" and h["rev_status_nm"] == "작성" and h["sheet_count"] == 6
    assert h["registered_by_nm"] and h["attach_group_seq"] and h["erp_pjt_no"] == "HRS-260202-001"
    assert sorted(x["item_no"] for x in o["sheets"]["items"]["rows"]) == ["TS-HPEV-01", "TS-HPEV-02"]
    assert o["sheets"]["items"]["rows"][0]["item_nm"].startswith("시험 품목")
    lst = c.post(f"{BASE}/query", json={"cond": {"item_seq": i1}}).json()["sheets"]["dwgs"]["rows"]
    assert [x["drawing_no"] for x in lst] == ["TS-D-001"]
    assert c.post(f"{BASE}/query", json={"cond": {"item_seq": 999999}}).json()["sheets"]["dwgs"]["rows"] == []
    dup = _create(c, codes, no="TS-D-001")
    assert dup.status_code == 409 and "이미 있는 도면번호" in dup.json()["message"]
    # 같은 품목을 두 번 연결할 수 없다
    h["_state"] = "U"
    r = c.post(f"{BASE}/save", json={"head": h, "sheets": {"items": [{"_state": "A", "item_seq": i1}]}})
    assert r.status_code == 422 and "이미 연결" in r.json()["errors"][0]["message"]


def test_grade_floor_by_linked_items(login_as, users, codes, db):  # 01 7.10 도면 등급 ≥ 연결 품목 등급
    with db() as s:
        i = mk_item(s, "TS-HPEV-03", "대외비")
    c = login_as("s20_reg")
    r = _create(c, codes, [i], no="TS-D-002", sec_grade=codes["inner"])
    assert r.status_code == 422 and "대외비" in r.json()["message"]


def test_approve_flow_and_four_eyes(login_as, users, codes):  # 01 5.20·7.10 검토 없이 작성 → 승인 → 유효, 등록자≠승인자, MD.DWG.APPROVE
    reg, boss, qa = login_as("s20_reg"), login_as("s20_boss"), login_as("s20_qa")
    dwg_seq = _create(reg, codes).json()["key"]["dwg_seq"]
    key = {"dwg_seq": dwg_seq}
    r = reg.post(f"{BASE}/actions/approve", json={"key": key})
    assert r.status_code == 403 and "작성자와 승인자" in r.json()["message"]
    assert qa.post(f"{BASE}/actions/approve", json={"key": key}).status_code == 403  # 읽기만(RW 없음)
    r = boss.post(f"{BASE}/actions/approve", json={"key": key})
    assert r.status_code == 200, r.text
    h = _open(reg, dwg_seq)["head"]
    assert h["rev_status_nm"] == "유효" and h["approved_by_nm"] and h["approved_at"]
    lst = reg.post(f"{BASE}/query", json={"cond": {"drawing_no": "TS-D-001"}}).json()["sheets"]["dwgs"]["rows"]
    assert lst[0]["cur_rev_no"] == "B" and lst[0]["sheet_count"] == 6 and lst[0]["drawing_no"] == "TS-D-001"
    # 유효한 개정은 고칠 수 없다. 새 개정은 Rev를 묻는다(설계가 정한 값), 같은 Rev는 거절
    h["_state"] = "U"
    h["change_summary"] = "몰래 고침"
    assert reg.post(f"{BASE}/save", json={"head": h, "sheets": {}}).status_code == 409
    r = reg.post(f"{BASE}/actions/new_rev", json={"key": key, "params": {"rev_no": "B"}})
    assert r.status_code == 409 and "이미 있는 Rev" in r.json()["message"]
    r = reg.post(f"{BASE}/actions/new_rev", json={"key": key, "params": {"rev_no": "C", "change_summary": "시트 7 추가"}})
    assert r.status_code == 200, r.text
    h2 = _open(reg, dwg_seq)["head"]
    assert h2["rev_no"] == "C" and h2["rev_status_nm"] == "작성" and h2["change_summary"] == "시트 7 추가"
    assert reg.post(f"{BASE}/actions/new_rev", json={"key": key, "params": {"rev_no": "D"}}).status_code == 409  # 진행 중
    # 도면 파일 없이는 승인할 수 없다
    r = boss.post(f"{BASE}/actions/approve", json={"key": key})
    assert r.status_code == 422 and "도면 파일" in r.json()["message"]
    # 새 개정이 유효가 되면 앞 개정은 폐지
    g = h2["attach_group_seq"]
    _upload(reg, group=g)
    assert boss.post(f"{BASE}/actions/approve", json={"key": key}).status_code == 200
    revs = {x["rev_no"]: x["status_nm"] for x in _open(reg, dwg_seq)["sheets"]["revs"]["rows"]}
    assert revs == {"C": "유효", "B": "폐지"}


def test_delete_and_obsolete(login_as, users, codes):  # 01 5.20 승인된 적 있으면 삭제 대신 폐지
    reg, boss = login_as("s20_reg"), login_as("s20_boss")
    d1 = _create(reg, codes, no="TS-D-010").json()["key"]
    assert reg.post(f"{BASE}/delete", json={"key": d1}).status_code == 200  # 작성뿐이면 지운다
    d2 = _create(reg, codes, no="TS-D-011").json()["key"]
    boss.post(f"{BASE}/actions/approve", json={"key": d2})
    assert reg.post(f"{BASE}/delete", json={"key": d2}).status_code == 409
    r = boss.post(f"{BASE}/actions/obsolete", json={"key": d2})
    assert r.status_code == 200
    assert _open(reg, d2["dwg_seq"])["head"]["rev_status_nm"] == "폐지"


def test_import_erp_drawing_numbers(login_as, users, db, codes):  # 01 5.20 [ERP 도면번호 가져오기]: 아직 없는 도면번호만, 품목 연결
    with db() as s:
        a1, a2 = mk_item(s, "TS-IMP-01", drawing_no="D-IMP-A"), mk_item(s, "TS-IMP-02", drawing_no="D-IMP-A")
        b = mk_item(s, "TS-IMP-03", drawing_no="D-IMP-B")
        mk_item(s, "TS-IMP-04")  # 도면번호 없음
    reg = login_as("s20_reg")
    _create(reg, codes, no="D-IMP-B")  # 이미 등록된 도면번호는 건너뛴다
    r = reg.post(f"{BASE}/actions/import_erp", json={})
    assert r.status_code == 200 and "품목 연결" in r.json()["message"]  # 시연 품목의 도면번호도 같이 들어올 수 있다
    rows = {x["drawing_no"]: x for x in reg.post(f"{BASE}/query", json={"cond": {"drawing_no": "D-IMP"}}).json()["sheets"]["dwgs"]["rows"]}
    assert set(rows) == {"D-IMP-A", "D-IMP-B"} and rows["D-IMP-A"]["cur_rev_no"] is None
    items = _open(reg, rows["D-IMP-A"]["dwg_seq"])["sheets"]["items"]["rows"]
    assert sorted(x["item_no"] for x in items) == ["TS-IMP-01", "TS-IMP-02"]
    assert reg.post(f"{BASE}/actions/import_erp", json={}).json()["message"].startswith("도면 0건")  # 다시 눌러도 겹치지 않는다
    # 개정이 없는 도면에 머리에서 Rev를 넣고 저장하면 첫 개정이 만들어진다
    o = _open(reg, rows["D-IMP-A"]["dwg_seq"])
    h = {**o["head"], "_state": "U", "rev_no": "A", "change_summary": "첫 등록", "effective_from": "2026-09-15",
         "sec_grade": codes["inner"], "data_origin": codes["origin"], "attach_group_seq": _upload(reg)}
    assert reg.post(f"{BASE}/save", json={"head": h, "sheets": {}}).status_code == 200
    assert _open(reg, rows["D-IMP-A"]["dwg_seq"])["head"]["rev_no"] == "A"


def test_view_drawing_and_pdm_url(login_as, users, codes, db):  # 01 5.20 [보기], PDM 주소 = 연결 품목의 도면URL
    with db() as s:
        i = mk_item(s, "TS-PDM-01")
        from mes.modules.md.models import MdItem

        s.get(MdItem, i).drawing_url = "https://pdm.example.test/D-1"
    reg = login_as("s20_reg")
    dwg_seq = _create(reg, codes, [i], no="TS-D-020", sec_grade=codes["secret"]).json()["key"]["dwg_seq"]
    assert _open(reg, dwg_seq)["head"]["pdm_url"] == "https://pdm.example.test/D-1"
    r = reg.post(f"{BASE}/actions/view", json={"key": {"dwg_seq": dwg_seq}})
    assert r.status_code == 200
    img = reg.get(r.json()["open_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
