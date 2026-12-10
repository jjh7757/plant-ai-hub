"""04-06 게이트 점검 기준 관리 (04 5.5절, 3.3절, 8.1절): 정의·조회·저장 규칙(복사된 항목은 지우지 않고 사용 해제만)·위로 아래로·권한."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.gr import services as gr
from pms.modules.gr.models import GrCheck, GrCheckTmpl, GrGate
from pms.modules.pj.models import WbStage

from .gkit import build, gates, synced

P6 = "/api/v1/pms/gr/04-06"


class P:
    def __init__(self, pjt_seq):
        self.pjt_seq = pjt_seq


def q(c, key=None):
    return c.post(f"{P6}/query", json={"cond": {}, "key": key} if key else {"cond": {}})


@pytest.fixture()
def world(db, make_user):
    u = dict(pm=make_user("gcpm", ["PM"]), pmo=make_user("gcpmo", ["PMO"]), dev=make_user("gcdev", ["GENERAL"]))
    with db() as s:
        u["stage1"] = s.scalar(select(WbStage.stage_seq).where(WbStage.gate_code == "GR1"))
        u["stage2"] = s.scalar(select(WbStage.stage_seq).where(WbStage.gate_code == "GR2"))
    return u


def test_5_5_def_and_rights(world, login_as, admin):
    """# 04 5.5·8.1: 이름·메뉴 `SET08`·왼쪽 표준 STAGE 목록 + 오른쪽 항목 표. 시스템 관리자와 PMO만(PM·일반은 403)."""
    d = login_as("gcpmo").get(f"{P6}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["layout"]["left"]) == ("게이트 점검 기준 관리", "SET08", ["stages"])
    sheets = {s["id"]: s for s in d["sheets"]}
    assert [c["label"] for c in sheets["items"]["columns"] if not c.get("hidden")] == [
        "순번", "평가 영역", "점검 항목", "점검 기준", "참고값 출처", "필수", "사용", "게이트에 복사됨"]
    assert [a["id"] for a in d["actions"]] == ["up", "down"] and sheets["stages"]["select_query"] is True
    assert admin.get(f"{P6}/def").status_code == 200
    for who in ("gcpm", "gcdev"):
        assert login_as(who).get(f"{P6}/def").status_code == 403


def test_5_5_stage_list_then_items_by_stage(db, world, login_as):
    """# 04 5.5: key 없는 조회는 STAGE 목록만(head null), 행을 고르면 그 STAGE의 항목. seed는 GR1에 5항목."""
    c = login_as("gcpmo")
    r = q(c).json()
    assert r["head"] is None and [x["gate_code"] for x in r["sheets"]["stages"]["rows"]][:6] == ["GR1", "GR2", "GR3", "GR4", "GR5", "GR6"]
    r = q(c, {"stage_seq": world["stage1"]}).json()
    assert r["head"]["gate_text"] == "GR1 착수 검토" and [x["sort_no"] for x in r["sheets"]["items"]["rows"]] == [1, 2, 3, 4, 5]
    assert r["sheets"]["items"]["rows"][0]["item_name"] == "계약 기술 사양 검토" and r["sheets"]["items"]["rows"][0]["copied"] is True  # 시연 프로젝트의 게이트가 이미 복사했다
    assert q(c, {"stage_seq": 99999}).status_code == 404


def test_5_5_add_update_delete_and_copied_rule(db, world, login_as, make_user):
    """# 04 5.5·3.3: 추가·고침은 새로 만들어지는 게이트부터 쓴다(이미 만든 게이트의 항목은 그대로). 이미 복사된 항목은 지울 수 없고 사용 해제만(409)."""
    c = login_as("gcpmo")
    head = {"stage_seq": world["stage1"]}
    area = code("4004", "품질")
    r = c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{"_state": "A", "area_cd": area, "item_name": "신규 항목", "criteria": "기준", "ref_src": "ISSUE", "is_required": True, "is_used": True}]}})
    assert r.status_code == 200, r.text
    rows = q(c, head).json()["sheets"]["items"]["rows"]
    new = rows[-1]
    assert (new["item_name"], new["sort_no"], new["ref_src"], new["is_required"]) == ("신규 항목", 6, "ISSUE", True)
    # 새 항목은 아직 복사되지 않아 지울 수 있다
    assert c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{**new, "_state": "D"}]}}).status_code == 200
    # 게이트가 만들어지면 복사된 항목이 된다
    with db() as s:
        p = build(s, "GC-1", pm=world["pm"], pmo=world["pmo"])
        synced(s, P(p.pjt_seq))
    rows = q(c, head).json()["sheets"]["items"]["rows"]
    assert all(x["copied"] for x in rows)
    gone = c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{**rows[0], "_state": "D"}]}})
    assert gone.status_code == 409 and "사용 해제" in gone.json()["message"]
    off = c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{**rows[0], "_state": "U", "is_used": False, "item_name": "바뀐 이름"}]}})
    assert off.status_code == 200
    with db() as s:
        # 이미 만든 게이트의 항목은 그대로, 새로 만드는 게이트부터 사용 해제가 반영된다
        old = gates(s, P(s.scalar(select(GrGate.pjt_seq).limit(1))))
        assert s.scalars(select(GrCheck.item_name).where(GrCheck.item_name == "계약 기술 사양 검토")).first() == "계약 기술 사양 검토"
        p2 = build(s, "GC-2", pm=world["pm"], pmo=world["pmo"])
        g2 = synced(s, P(p2.pjt_seq))["GR1"]
        names = [r.item_name for r in s.scalars(select(GrCheck).where(GrCheck.gate_seq == g2.gate_seq, GrCheck.review_no == 0))]
        assert "바뀐 이름" not in names and len(names) == 4 and old is not None
    assert gr is not None


def test_5_5_validation_errors_and_up_down(db, world, login_as):
    """# 04 5.5: 평가 영역·점검 항목 필수(422), 참고값 출처는 정해진 값만, 위로·아래로는 순번을 서로 바꾼다."""
    c = login_as("gcpmo")
    head = {"stage_seq": world["stage2"]}
    assert c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{"_state": "A", "item_name": "이름만"}]}}).status_code == 422
    assert c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{"_state": "A", "area_cd": code("4004", "품질")}]}}).status_code == 422
    assert c.post(f"{P6}/save", json={"head": head, "sheets": {"items": [{"_state": "A", "area_cd": code("4004", "품질"), "item_name": "x", "ref_src": "ZZZ"}]}}).status_code == 422
    assert c.post(f"{P6}/save", json={"head": None, "sheets": {}}).status_code == 404
    rows = q(c, head).json()["sheets"]["items"]["rows"]
    first, second = rows[0], rows[1]
    assert c.post(f"{P6}/actions/down", json={"rows": [first]}).status_code == 200
    now = q(c, head).json()["sheets"]["items"]["rows"]
    assert [x["tmpl_seq"] for x in now][:2] == [second["tmpl_seq"], first["tmpl_seq"]] and [x["sort_no"] for x in now] == list(range(1, len(now) + 1))
    assert c.post(f"{P6}/actions/up", json={"rows": [now[0]]}).status_code == 200  # 맨 위는 그대로
    assert [x["tmpl_seq"] for x in q(c, head).json()["sheets"]["items"]["rows"]][:2] == [second["tmpl_seq"], first["tmpl_seq"]]
    assert c.post(f"{P6}/actions/up", json={"rows": []}).status_code == 422
    assert login_as("gcdev").post(f"{P6}/actions/up", json={"rows": [first]}).status_code == 403
    _ = (GrCheckTmpl,)
