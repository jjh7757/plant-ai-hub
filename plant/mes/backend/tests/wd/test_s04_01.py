"""04-01 WPS등록 화면 (MES 04 5.9절): 화면 정의, 저장·조회, 개정 처리 버튼, 권한(화면·기능·등급), 422·409."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from mes import core
from mes.modules.md.models import MdWorker
from mes.modules.sy.seed.s120_groups import add_data_auth
from mes.modules.wd import wps_services as ws
from mes.modules.wd.models import WdWps, WdWpsRev

from ..md.docs_util import pdf
from .helpers import make_joint, make_pqr, make_wps

BASE = "/api/v1/mes/wd/04-01"
ACT = ("new_rev", "submit", "approve", "reject", "abolish", "view")


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s01_edit", groups=["WELDENG"], plant="P1"), "qa": make_user("s01_qa", groups=["QAMGR"], plant="P1"),
            "both": make_user("s01_both", groups=["WELDENG", "QAMGR"], plant="P1"), "view": make_user("s01_view", groups=["VIEWER"], plant="P1"),
            "none": make_user("s01_none", plant="P1")}


@pytest.fixture()
def pqr(db):
    with db() as s:
        return make_pqr(s, "PQR-S01").pqr_seq


@pytest.fixture()
def ids(db):
    with db() as s:
        return {"g_inner": core.code("1511", "사내"), "g_secret": core.code("1511", "대외비"), "origin": core.code("1512", "자사"),
                "st": {n: core.code("1510", n) for n in ("작성", "검토", "승인", "유효", "폐지")}, "gt": core.code("4505", "루트"),
                "gt_cap": core.code("4505", "캡"), "gtaw": core.code("4501", "GTAW"), "smaw": core.code("4501", "SMAW"),
                "var_need": core.code("4502", "필수"), "var_free": core.code("4502", "비필수")}


def head(ids, **over):
    h = {"_state": "A", "wps_no": "WPS-S01-1", "title": "시험 WPS", "rev_no": "0", "joint_design": "V형 60°", "positions": "1g,5G",
         "sec_grade": ids["g_inner"], "data_origin": ids["origin"], "use_yn": True}
    h.update(over)
    return h


def combo_row(pqr, **over):
    r = {"_state": "A", "p_no_a": "1", "p_no_b": "1", "thk_min_mm": "3", "thk_max_mm": "25", "filler_spec": "SFA-5.18", "filler_class": "ER70S-2",
         "f_no": "6", "preheat_min_c": 10, "interpass_max_c": 250, "pqr_seq": pqr}
    r.update(over)
    return r


def layers(ids):
    return [{"_state": "A", "layer_kind": ids["gt"], "process": ids["gtaw"]}, {"_state": "A", "layer_kind": ids["gt_cap"], "process": ids["smaw"]}]


def create(c, ids, pqr, **over):
    r = c.post(f"{BASE}/save", json={"head": head(ids, **over), "sheets": {"combo": [combo_row(pqr)], "layer": layers(ids)}})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def open_(c, key):
    r = c.post(f"{BASE}/query", json={"cond": {}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()


def act(c, name, key, **kw):
    return c.post(f"{BASE}/actions/{name}", json={"key": key, **kw})


def upload(c, group, *, grade="2"):
    r = c.post("/api/v1/mes/sy/attach?program_id=04-01", data={"sec_grade": grade, "data_origin": "1", "group_seq": str(group)},
               files={"file": ("wps.pdf", pdf())})
    assert r.status_code == 200, r.text


def test_definition_and_screen_permission(login_as, users):  # 04 5.9 화면 정의 + 01 7.1 화면 권한
    body = login_as("s01_edit").get(f"{BASE}/def").json()["def"]
    assert body["name"] == "WPS등록" and body["attach"] is True and body["layout"]["left"] == ["list"]
    assert {a["id"]: a["label"] for a in body["actions"]} == {"new_rev": "새 개정", "submit": "검토 요청", "view": "본문 보기"}  # 승인류는 용접관리에 없다
    assert [t["label"] for t in body["tabs"]] == ["적용 조합", "층", "변경 변수", "개정 이력", "쓰는 이음"]
    assert {j["id"]: j["target"] for j in body["jumps"]} == {"to_usage": "04-03", "to_pqr": "04-02"}
    assert [f["label"] for f in body["cond"]] == ["WPS 번호", "제목", "프로세스", "개정상태", "P번호", "유효만"]
    heads = {f["name"]: f["label"] for f in body["head"]["fields"]}
    assert heads["wps_no"] == "WPS 번호" and heads["title"] == "제목" and heads["current_rev_no"] == "유효 Rev" and heads["joint_design"] == "이음 형상"
    assert heads["positions"] == "자세" and heads["written_by_nm"] == "작성한 사람" and heads["approved_by_nm"] == "승인한 사람"
    combos = {f["name"]: f for f in next(x for x in body["sheets"] if x["id"] == "combo")["columns"]}
    assert combos["p_no_a"]["label"] == "P번호 A" and combos["pqr_seq"]["label"] == "받치는 PQR" and combos["pqr_seq"]["required"]
    qa = login_as("s01_qa").get(f"{BASE}/def").json()["def"]
    assert {a["id"] for a in qa["actions"]} == {"approve", "reject", "abolish", "view"}
    v = login_as("s01_view").get(f"{BASE}/def").json()
    assert "save" not in v["def"]["buttons"] and {a["id"] for a in v["def"]["actions"]} == {"view"}
    assert login_as("s01_none").get(f"{BASE}/def").status_code == 403


def test_viewer_and_unprivileged_writes_forbidden(login_as, users, ids, pqr):  # 01 7.1: 읽기만 하면 쓰기 403. 기능 권한 없으면 읽고쓰기여도 403
    v = login_as("s01_view")
    assert v.post(f"{BASE}/save", json={"head": head(ids), "sheets": {}}).status_code == 403
    assert act(v, "submit", {"wps_seq": 1}).status_code == 403
    assert login_as("s01_none").post(f"{BASE}/query", json={"cond": {}}).status_code == 403
    qa = login_as("s01_qa")  # 품질책임자는 폴더 RW지만 `WD.WPS.EDIT`가 없다
    r = qa.post(f"{BASE}/save", json={"head": head(ids), "sheets": {}})
    assert r.status_code == 403 and "WD.WPS.EDIT" in r.json()["message"]
    assert act(qa, "new_rev", {"wps_seq": 1}).status_code == 403
    e = login_as("s01_edit")
    assert act(e, "approve", {"wps_seq": 1}).status_code == 403 and act(e, "abolish", {"wps_seq": 1}).status_code == 403
    assert e.post(f"{BASE}/delete", json={"key": {"wps_seq": 1}}).status_code in (404, 409)  # 용접관리는 삭제 기능이 있다(대상이 없을 뿐)


def test_create_and_query(login_as, users, ids, pqr):  # 04 5.9 저장 → 머리·탭 조회. 자세 정리, 프로세스는 층에서 모음, 작성자 표시
    c = login_as("s01_edit")
    key = create(c, ids, pqr)
    r = open_(c, key)
    h = r["head"]
    assert h["wps_no"] == "WPS-S01-1" and h["rev_no"] == "0" and h["status"] == ids["st"]["작성"] and h["status_nm"] == "작성"
    assert h["positions"] == "1G,5G" and h["processes"] == "GTAW+SMAW" and h["written_by_nm"] and h["approved_by_nm"] is None
    assert h["current_rev_no"] is None and h["sec_grade_nm"] == "사내" and h["data_origin_nm"] == "자사" and h["attach_group_seq"]
    sh = r["sheets"]
    assert [(x["combo_no"], x["p_no_a"], x["pqr_no"]) for x in sh["combo"]["rows"]] == [(1, "1", "PQR-S01")]
    assert [x["layer_kind_nm"] for x in sh["layer"]["rows"]] == ["루트", "캡"] and [x["sort_no"] for x in sh["layer"]["rows"]] == [1, 2]
    assert [x["rev_no"] for x in sh["revs"]["rows"]] == ["0"] and sh["usage"]["rows"] == []
    lst = c.post(f"{BASE}/query", json={"cond": {}}).json()
    assert lst["head"] is None and "WPS-S01-1" in [x["wps_no"] for x in lst["sheets"]["list"]["rows"]]
    one = c.post(f"{BASE}/query", json={"cond": {}, "key": {"wps_seq": key["wps_seq"]}, "from": "list"}).json()
    assert one["head"]["wps_no"] == "WPS-S01-1" and "list" not in one["sheets"]


def test_required_and_row_errors_422(login_as, users, ids, pqr):  # 422: block·row·field
    c = login_as("s01_edit")
    r = c.post(f"{BASE}/save", json={"head": {"_state": "A", "title": "제목만"}, "sheets": {}})
    assert r.status_code == 422
    fields = {(e["block"], e["field"]) for e in r.json()["errors"]}
    assert {("head", "wps_no"), ("head", "rev_no"), ("head", "joint_design"), ("head", "positions"), ("head", "sec_grade")} <= fields
    r = c.post(f"{BASE}/save", json={"head": head(ids), "sheets": {"combo": [combo_row(pqr), combo_row(None)]}})  # 필수 검사(화면 틀)
    assert r.status_code == 422 and {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]} == {("combo", 1, "pqr_seq")}
    r = c.post(f"{BASE}/save", json={"head": head(ids), "sheets": {"combo": [combo_row(pqr, thk_max_mm="1")]}})  # 행 규칙(서비스)
    assert r.status_code == 422 and {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]} == {("combo", 0, "thk_max_mm")}
    r = c.post(f"{BASE}/save", json={"head": head(ids, positions="가나"), "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "positions"
    r = c.post(f"{BASE}/save", json={"head": head(ids), "sheets": {"layer": [{"_state": "A", "layer_kind": ids["gt"], "process": ids["gtaw"]},
                                                                                {"_state": "A", "layer_kind": ids["gt"], "process": ids["smaw"]}]}})
    assert r.status_code == 422 and {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]} == {("layer", 0, "layer_kind"), ("layer", 1, "layer_kind")}
    assert c.post(f"{BASE}/query", json={"cond": {"wps_no": "WPS-S01-1"}}).json()["sheets"]["list"]["rows"] == []  # 실패한 저장은 아무것도 남기지 않는다


def test_duplicate_wps_no_conflict(login_as, users, ids, pqr):  # 04 5.9 WPS 번호★(중복 불가): 409
    c = login_as("s01_edit")
    create(c, ids, pqr)
    r = c.post(f"{BASE}/save", json={"head": head(ids), "sheets": {}})
    assert r.status_code == 409 and "WPS-S01-1" in r.json()["message"]


def test_combo_needs_certified_pqr(login_as, db, users, ids, pqr):  # 04 5.10 규칙 ①: 인증 전 PQR은 WPS 조합에 고를 수 없다
    with db() as s:
        draft = make_pqr(s, "PQR-S01D", status="작성").pqr_seq
    c = login_as("s01_edit")
    r = c.post(f"{BASE}/save", json={"head": head(ids), "sheets": {"combo": [combo_row(draft)]}})
    assert r.status_code == 422 and r.json()["errors"][0] == {"block": "combo", "row": 0, "field": "pqr_seq", "message": "인증된 PQR만 고를 수 있습니다."}


def test_full_flow_submit_approve(login_as, users, ids, pqr):  # 04 5.9·7.1: 작성 → 검토 요청 → 승인 → 유효, 앞 개정은 폐지
    e, qa = login_as("s01_edit"), login_as("s01_qa")
    key = create(e, ids, pqr)
    h = open_(e, key)["head"]
    r = act(e, "submit", key)  # 본문 파일이 없다
    assert r.status_code == 422 and "본문 파일" in r.json()["message"]
    upload(e, h["attach_group_seq"])
    r = act(e, "submit", key)
    assert r.status_code == 200 and r.json()["open"] == {"program_id": "04-01", "key": {"wps_rev_seq": h["wps_rev_seq"]}}
    assert open_(e, key)["head"]["status_nm"] == "검토"
    assert e.post(f"{BASE}/save", json={"head": {**open_(e, key)["head"], "joint_design": "다른 형상", "_state": "U"}, "sheets": {}}).status_code == 409
    assert act(e, "approve", key).status_code == 403  # 용접관리는 승인 권한이 없다
    r = act(qa, "approve", key)
    assert r.status_code == 200, r.text
    h2 = open_(qa, key)["head"]
    assert h2["status_nm"] == "유효" and h2["current_rev_no"] == "0" and h2["approved_by_nm"] and h2["approved_at"]
    # 유효 개정은 고칠 수 없다
    r = e.post(f"{BASE}/save", json={"head": {**h2, "_state": "U", "joint_design": "다른 형상"}, "sheets": {}})
    assert r.status_code == 409 and "새 개정" in r.json()["message"]
    # 같은 값 그대로 저장은 통과, 그리고 [새 개정] → 작성 개정 하나가 더 생긴다
    assert e.post(f"{BASE}/save", json={"head": {**h2, "_state": "U"}, "sheets": {}}).status_code == 200
    r = act(e, "new_rev", {"wps_seq": key["wps_seq"]})
    assert r.status_code == 200 and "Rev.1" in r.json()["message"]
    assert act(e, "new_rev", {"wps_seq": key["wps_seq"]}).status_code == 409  # 진행 중인 개정이 있다
    new_key = r.json()["open"]["key"]
    h3 = open_(e, new_key)["head"]
    assert h3["rev_no"] == "1" and h3["status_nm"] == "작성" and h3["current_rev_no"] == "0"
    assert [x["rev_no"] for x in open_(e, new_key)["sheets"]["revs"]["rows"]] == ["1", "0"]
    # 목록과 [개정 이력]에서 옛 개정을 열면 그 개정이 열리고 고칠 수 없다
    old = open_(e, {"wps_rev_seq": h["wps_rev_seq"]})["head"]
    assert old["rev_no"] == "0" and old["status_nm"] == "유효"


def test_four_eyes_via_screen(login_as, users, ids, pqr):  # 04 7.1 네 눈: 작성한 사람이 승인하면 403
    b = login_as("s01_both")
    key = create(b, ids, pqr)
    upload(b, open_(b, key)["head"]["attach_group_seq"])
    assert act(b, "submit", key).status_code == 200
    r = act(b, "approve", key)
    assert r.status_code == 403 and "달라야" in r.json()["message"]
    assert act(b, "reject", key).status_code == 200  # 반려는 된다(작성으로 돌아감)
    assert open_(b, key)["head"]["status_nm"] == "작성"


def test_required_change_needs_pqr_via_screen(login_as, db, users, ids, pqr):  # 04 7.1 필수 변수: 새 PQR 없이는 저장도 승인도 못한다
    with db() as s:
        new_pqr = make_pqr(s, "PQR-S01N").pqr_seq
    e = login_as("s01_edit")
    key = create(e, ids, pqr)
    r = e.post(f"{BASE}/save", json={"head": {**open_(e, key)["head"], "_state": "U"},
                                      "sheets": {"change": [{"_state": "A", "item": "예열", "var_kind": ids["var_need"]}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pqr_seq" and r.json()["errors"][0]["block"] == "change"
    r = e.post(f"{BASE}/save", json={"head": {**open_(e, key)["head"], "_state": "U"},
                                      "sheets": {"change": [{"_state": "A", "item": "예열", "var_kind": ids["var_need"], "pqr_seq": new_pqr},
                                                            {"_state": "A", "item": "청소", "var_kind": ids["var_free"]}]}})
    assert r.status_code == 200, r.text
    rows = open_(e, key)["sheets"]["change"]["rows"]
    assert [(x["item"], x["var_kind_nm"], x["pqr_no"]) for x in rows] == [("예열", "필수", "PQR-S01N"), ("청소", "비필수", None)]
    assert rows[0]["recorded_by_nm"]


def test_list_filters(login_as, db, users, ids, pqr):  # 04 5.9 조회조건: WPS 번호·제목·프로세스·개정상태·P번호·유효만
    with db() as s:
        a = make_wps(s, "WPS-S01-A", title="알파 용접", processes=("GTAW",), status="유효", combos=[dict(p_no_a="8", p_no_b="8")])
        b = make_wps(s, "WPS-S01-B", title="베타 용접", processes=("SMAW",), status="작성", layers=[("루트", "SMAW")])
    c = login_as("s01_edit")

    def nos(**cond):
        rows = c.post(f"{BASE}/query", json={"cond": cond}).json()["sheets"]["list"]["rows"]
        return sorted(x["wps_no"] for x in rows if x["wps_no"].startswith("WPS-S01-"))

    assert nos() == ["WPS-S01-A", "WPS-S01-B"] and nos(wps_no="-A") == ["WPS-S01-A"] and nos(title="베타") == ["WPS-S01-B"]
    assert nos(process=ids["gtaw"]) == ["WPS-S01-A"] and nos(process=ids["smaw"]) == ["WPS-S01-B"]
    assert nos(rev_status=ids["st"]["유효"]) == ["WPS-S01-A"] and nos(rev_status=ids["st"]["작성"]) == ["WPS-S01-B"]
    assert nos(p_no="8") == ["WPS-S01-A"] and nos(p_no="9") == [] and nos(valid_only=True) == ["WPS-S01-A"]
    row = next(x for x in c.post(f"{BASE}/query", json={"cond": {}}).json()["sheets"]["list"]["rows"] if x["wps_no"] == "WPS-S01-A")
    assert row["current_rev_no"] == "1" and row["status_nm"] == "유효" and row["processes"] == "GTAW" and a.rev.rev_no == "1" and b is not None


def test_grade_ceiling_hides_and_blocks(login_as, db, users, ids):  # 04 8.3: 열람 상한보다 높은 WPS는 목록에서 가리고 열 수 없다
    with db() as s:
        make_wps(s, "WPS-S01-LO", grade="사내")
        make_wps(s, "WPS-S01-HI", grade="대외비")
        hi_rev = s.scalars(select(WdWpsRev).join(WdWps, WdWps.wps_seq == WdWpsRev.wps_seq).where(WdWps.wps_no == "WPS-S01-HI")).one()
        hi_key = {"wps_seq": hi_rev.wps_seq, "wps_rev_seq": hi_rev.wps_rev_seq}
        add_data_auth(s, "등급", worker_seq=users["edit"].worker_seq, max_grade="사내")
    c = login_as("s01_edit")
    rows = c.post(f"{BASE}/query", json={"cond": {}}).json()["sheets"]["list"]["rows"]
    nos = {x["wps_no"] for x in rows}
    assert "WPS-S01-LO" in nos and "WPS-S01-HI" not in nos
    assert c.post(f"{BASE}/query", json={"cond": {}, "key": hi_key}).status_code == 403
    assert act(c, "view", hi_key).status_code == 403 and act(c, "submit", hi_key).status_code == 403
    q = login_as("s01_qa")  # 상한이 기본(대외비)인 사람은 본다
    assert "WPS-S01-HI" in {x["wps_no"] for x in q.post(f"{BASE}/query", json={"cond": {}}).json()["sheets"]["list"]["rows"]}
    assert q.post(f"{BASE}/query", json={"cond": {}, "key": hi_key}).status_code == 200


def test_optimistic_lock_409(login_as, users, ids, pqr):  # 규격 2.2: 머리의 updated_at이 다르면 409
    e = login_as("s01_edit")
    key = create(e, ids, pqr)
    h = open_(e, key)["head"]
    r = e.post(f"{BASE}/save", json={"head": {**h, "_state": "U", "backing": "세라믹", "updated_at": "2020-01-01T00:00:00"}, "sheets": {}})
    assert r.status_code == 409
    assert e.post(f"{BASE}/save", json={"head": {**h, "_state": "U", "backing": "세라믹"}, "sheets": {}}).status_code == 200
    assert open_(e, key)["head"]["backing"] == "세라믹"


def test_abolish_action(login_as, db, users, ids):  # 04 5.9 [폐지]: 유효 개정을 폐지, 권한은 `WD.WPS.APPROVE`
    with db() as s:
        h = make_wps(s, "WPS-S01-AB", status="유효")
        key = {"wps_seq": h.wps.wps_seq, "wps_rev_seq": h.rev.wps_rev_seq}
    qa = login_as("s01_qa")
    assert act(qa, "abolish", key).status_code == 200
    r = open_(qa, key)["head"]
    assert r["status_nm"] == "폐지" and r["abolished_date"] and r["current_rev_no"] is None
    assert act(qa, "abolish", key).status_code == 409


def test_delete_draft_rev_and_wps(login_as, db, users, ids, pqr):  # 04 5.9 삭제(작성 개정만)
    e = login_as("s01_edit")
    key = create(e, ids, pqr)
    r = e.post(f"{BASE}/delete", json={"key": key})
    assert r.status_code == 200 and "WPS도" in r.json()["message"]
    assert e.post(f"{BASE}/query", json={"cond": {}, "key": key}).status_code == 404
    with db() as s:
        v = make_wps(s, "WPS-S01-DV", status="유효")
        vk = {"wps_seq": v.wps.wps_seq, "wps_rev_seq": v.rev.wps_rev_seq}
    assert e.post(f"{BASE}/delete", json={"key": vk}).status_code == 409


def test_usage_tab_and_jumps(login_as, db, users, ids):  # 04 5.9 탭 [쓰는 이음], Jump [WPS적용현황]·[PQR등록]
    with db() as s:
        h = make_wps(s, "WPS-S01-US", status="유효")
        make_joint(s, h.rev, h.combos[0], "S01-CW-001")
        make_joint(s, h.rev, h.combos[0], "S01-CW-002", status="취부")
        make_joint(s, h.rev, h.combos[0], "S01-CW-003", status="취부")
        make_joint(s, h.rev, h.combos[0], "S01-CW-004", is_void=True)
        key, pqr_seq = {"wps_seq": h.wps.wps_seq}, h.pqr.pqr_seq
    c = login_as("s01_edit")
    rows = open_(c, key)["sheets"]["usage"]["rows"]
    assert sorted((x["status_nm"], x["joint_cnt"]) for x in rows) == [("미착수", 1), ("취부", 2)]  # 무효는 세지 않는다
    r = c.post(f"{BASE}/jump/to_usage", json={"rows": [{"wps_no": "WPS-S01-US"}]})
    assert r.status_code == 200 and r.json()["program_id"] == "04-03" and r.json()["cond"]["wps_no"] == "WPS-S01-US"
    assert r.json()["cond"]["plant_seq"]  # 04-03의 공장★ 조건을 채워 준다
    r = c.post(f"{BASE}/jump/to_pqr", json={"rows": [{"pqr_seq": pqr_seq}]})
    assert r.status_code == 200 and r.json()["key"] == {"pqr_seq": pqr_seq}
    assert c.post(f"{BASE}/jump/to_pqr", json={"rows": []}).status_code == 422


def test_view_action_opens_body(login_as, db, users, ids):  # 04 5.9 [본문 보기]: 첨부의 첫 파일 주소를 준다(열람 판정은 첨부 API)
    with db() as s:
        h = make_wps(s, "WPS-S01-VW", status="유효")
        nofile = make_wps(s, "WPS-S01-VW2", status="유효", with_file=False)
        key, key2, grp = {"wps_seq": h.wps.wps_seq}, {"wps_seq": nofile.wps.wps_seq}, h.rev.attach_group_seq
    c = login_as("s01_view")
    r = act(c, "view", key)
    assert r.status_code == 200 and r.json()["open_url"].startswith(f"/api/v1/mes/sy/attach/{grp}/1?program_id=04-01")
    assert c.get(r.json()["open_url"]).status_code == 200
    assert act(c, "view", key2).status_code == 422


def test_attach_blocked_after_review(login_as, users, ids, pqr):  # 04 머리말: 작성이 아닌 개정의 첨부는 바꿀 수 없다(첨부 API)
    e = login_as("s01_edit")
    key = create(e, ids, pqr)
    grp = open_(e, key)["head"]["attach_group_seq"]
    upload(e, grp)
    assert act(e, "submit", key).status_code == 200
    r = e.post("/api/v1/mes/sy/attach?program_id=04-01", data={"sec_grade": "2", "data_origin": "1", "group_seq": str(grp)},
               files={"file": ("x.pdf", pdf())})
    assert r.status_code == 409
    assert e.get(f"/api/v1/mes/sy/attach/{grp}?program_id=04-01").status_code == 200  # 목록은 읽는다


def test_new_rev_checks_grade_ceiling(login_as, db, users, ids):  # [새 개정]은 가장 나중 개정을 복사하므로 그 개정 등급이 열람 상한 이하여야 한다
    with db() as s:
        hi = make_wps(s, "WPS-S01-NRH", grade="대외비", status="유효")
        lo = make_wps(s, "WPS-S01-NRL", grade="사내", status="유효")
        hi_seq, lo_seq = hi.wps.wps_seq, lo.wps.wps_seq
        add_data_auth(s, "등급", worker_seq=users["edit"].worker_seq, max_grade="사내")
    c = login_as("s01_edit")
    assert act(c, "new_rev", {"wps_seq": hi_seq}).status_code == 403  # 이전에는 200으로 복제됐다
    with db() as s:
        assert len(s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == hi_seq)).all()) == 1
    assert act(c, "new_rev", {"wps_seq": lo_seq}).status_code == 200
