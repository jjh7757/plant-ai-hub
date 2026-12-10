"""05-01 모듈·설비 관리, 05-02 호기 상세, 05-03 모듈 상세 (05 5.1~5.3절, 7.2절, 8절): 정의·트리·배지·필터·권한(403·409·422)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.mf import services as mf
from pms.modules.mf.models import MfModule
from pms.modules.pj.models import WbTask

from .mfkit import ncr_row, post

L = "/api/v1/pms/mf"
P1, P2, P3 = f"{L}/05-01", f"{L}/05-02", f"{L}/05-03"


def q(c, base, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(f"{base}/query", json=body)


def tree(r):
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["tree"]["rows"]


def test_5_1_def_names_menu_badges(mfw, login_as):
    """# 05 5.1·8.1: 이름·메뉴코드(MFG02, 프로젝트 안 PIN12)·조회조건·건수 배지는 설계서 글자 그대로."""
    c = login_as("mfdev")
    d = c.get(f"{P1}/def").json()["def"]
    assert d["name"] == "모듈·설비 관리" and d["menu_cd"] == ["MFG02", "PIN12"]
    assert [f["label"] for f in d["cond"]] == ["프로젝트", "호기", "모듈 구분", "작업 상태", "담당 부서", "미결 NCR 있는 것만", "경고 자재 있는 것만", "완료 모듈 숨기기"]
    assert [b["label"] for b in d["badges"]] == ["전체 모듈", "시작전", "진행중", "지연", "완료", "NCR 있음", "자재 경고"]
    leaves = []

    def walk(n):
        if "program_id" in n:
            leaves.append((n["program_id"], n.get("name")))
        for ch in n.get("children", []):
            walk(ch)

    for n in c.get("/api/v1/pms/sy/menu").json()["menu"] if isinstance(c.get("/api/v1/pms/sy/menu").json(), dict) else c.get("/api/v1/pms/sy/menu").json():
        walk(n)
    assert any(p == "05-01" for p, _ in leaves)
    assert not any(p in ("05-02", "05-03", "05-05", "05-14") for p, _ in leaves)          # 창은 메뉴에 없다


def test_5_1_tree_levels_and_columns(mfw, login_as, client, key):
    """# 05 5.1 표·규칙 ①②③: 프로젝트(0) > 호기(1) > 모듈(2) > 하위 작업(3). 모듈 줄: 모듈 번호·모듈명(머리 뗌)·하위 작업 `0/4`, 미결 NCR 수. 호기·프로젝트의 모듈 `0/1`."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3])])
    c = login_as("mfpm")
    rows = tree(q(c, P1, {"pjt_seq": w["pjt"]}))
    kinds = [(r["level"], r["node_kind"]) for r in rows]
    assert kinds[0] == (0, "프로젝트") and kinds.count((1, "호기")) == 2 and kinds.count((2, "모듈")) == 1 and kinds.count((3, "작업")) == 4
    pj, u2 = rows[0], next(r for r in rows if r["node_kind"] == "호기" and r["unit_seq"] == w["u2"])
    mod = next(r for r in rows if r["node_kind"] == "모듈")
    assert pj["pjt_no"] == "MFW-1" and pj["module_text"] == "0/1" and pj["ncr_cnt"] == 1 and pj["pm_name"] == "mfpm님"
    assert u2["ship_status"] == "미납품" and u2["module_text"] == "0/1" and u2["ncr_cnt"] == 1 and u2["due_date"] == "2027-03-31"
    assert (mod["module_no"], mod["module_name"], mod["module_text"], mod["ncr_cnt"], mod["mat_cnt"]) == ("MOD-01", "고압 모듈", "0/4", 1, 0)
    assert mod["tree_name"].endswith("MOD-01 고압 모듈") and mod["tree_name"].startswith("　　")
    weld = next(r for r in rows if r["node_kind"] == "작업" and "용접" in r["tree_name"])
    assert weld["ncr_cnt"] == 1 and weld["assignee_name"] == "mfdev님" and weld["proc_name"] == "용접"
    assert next(r for r in rows if r["node_kind"] == "호기" and r["unit_seq"] == w["u1"])["module_text"] == "—"


def test_5_1_badges_and_filters(mfw, login_as, client, key, db):
    """# 05 5.1 건수 배지·조회조건: 배지는 모듈 줄 수. NCR 있는 것만·상태·완료 숨기기가 걸리면 그 모듈이 있는 호기·프로젝트만 남는다."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3])])
    with db() as s:
        s.scalars(select(WbTask).where(WbTask.task_key == w["mod_key"])).one().status_cd = code("3010", "지연")
    c = login_as("mfpm")
    r = q(c, P1, {"pjt_seq": w["pjt"]})
    assert r.json()["badges"] == {"all": 1, "todo": 0, "doing": 0, "delay": 1, "done": 0, "ncr": 1, "mat": 0}
    assert len(tree(q(c, P1, {"pjt_seq": w["pjt"], "ncr_only": True}))) > 0
    assert tree(q(c, P1, {"pjt_seq": w["pjt"], "mat_only": True})) == []
    assert tree(q(c, P1, {"pjt_seq": w["pjt"], "status_cd": code("3010", "완료")})) == []
    assert tree(q(c, P1, {"pjt_seq": w["pjt"], "hide_done": True})) != []
    assert tree(q(c, P1, {"pjt_seq": w["pjt"], "module_kind_cd": code("5001", "드럼")})) == []
    only_u1 = tree(q(c, P1, {"pjt_seq": w["pjt"], "unit_seq": w["u1"]}))
    assert only_u1 == [] or all(r["node_kind"] != "모듈" for r in only_u1)
    d = c.get(f"{P1}/def").json()["def"]["badges"]
    assert d[3]["cond"]["status_cd"] == code("3010", "지연") and d[5]["cond"]["ncr_only"] is True


def test_8_2_visible_projects_only_and_403(mfw, login_as, make_user):
    """# 05 8.2·01 7.2: 참여하지 않은 사람은 프로젝트를 지정하면 403, 비우면 그 프로젝트 줄이 없다. 협력업체는 메뉴가 없어 403(8.1)."""
    out = login_as("mfout")
    assert q(out, P1, {"pjt_seq": mfw["pjt"]}).status_code == 403
    assert all(r.get("pjt_seq") != mfw["pjt"] for r in tree(q(out, P1)))
    assert any(r.get("pjt_seq") == mfw["pjt"] for r in tree(q(login_as("mfpm"), P1)))
    make_user("mfpartner", ["PARTNER"], kind="협력업체")
    assert q(login_as("mfpartner"), P1).status_code == 403
    assert login_as("mfpartner").get(f"{P2}/def").status_code == 403


def test_5_1_jumps(mfw, login_as):
    c = login_as("mfpm")
    rows = tree(q(c, P1, {"pjt_seq": mfw["pjt"]}))
    mod = next(r for r in rows if r["node_kind"] == "모듈")
    u = next(r for r in rows if r["node_kind"] == "호기" and r["unit_seq"] == mfw["u2"])
    assert c.post(f"{P1}/jump/open_module", json={"rows": [mod]}).json()["key"] == {"module_seq": mfw["module_seq"]}
    assert c.post(f"{P1}/jump/open_unit", json={"rows": [mod]}).json()["program_id"] == "05-02"
    assert c.post(f"{P1}/jump/open_task", json={"rows": [mod]}).json() == {"program_id": "02-07", "key": {"task_seq": mod["task_seq"]}}
    assert c.post(f"{P1}/jump/open_module", json={"rows": [u]}).status_code == 422                  # 호기 줄은 모듈이 아니다
    assert c.post(f"{P1}/jump/open_unit", json={"rows": []}).status_code == 422


def test_5_2_unit_detail(mfw, login_as):
    """# 05 5.2: 머리·탭(기본정보·납품품목·모듈·출하 실적·변경 이력). 고칠 칸이 없다(저장 405 아닌 403)."""
    c = login_as("mfdev")
    r = q(c, P2, key={"unit_seq": mfw["u2"]})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert (h["erp_unit_no"], h["pjt_no"], h["ship_status"], h["deliv_plan_date"], h["shift_days"]) == ("MFW-1-02", "MFW-1", "미납품", "2027-03-31", 0)
    assert [m["module_no"] for m in j["sheets"]["modules"]["rows"]] == ["MOD-01"] and j["sheets"]["modules"]["rows"][0]["module_text"] == "0/4"
    assert set(j["sheets"]) == {"deliv", "modules", "ship", "hist"}
    d = c.get(f"{P2}/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["기본정보", "납품품목", "모듈", "출하 실적", "변경 이력"] and d["buttons"] == ["query"]
    assert q(login_as("mfout"), P2, key={"unit_seq": mfw["u2"]}).status_code == 403
    assert q(c, P2, key={"unit_seq": 999999}).status_code == 404
    assert q(c, P2).status_code == 422


def test_5_2_unit_detail_history_and_deliv_items(mfw, db, login_as):
    """# 05 5.2·7.1: 변경 이력 탭은 `mf_unit_hist`, 납품품목 탭은 그 호기의 품목(잔량 = 납품수량 − 기납품수량)."""
    with db() as s:
        out = mf.save_units(s, pjt_seq=mfw["pjt"], rev="01", if_no="IF-PMS-03", units=[{"unit_no": "MFW-1-02", "deliv_plan_date": "2027-04-10"}],
                            deliv_items=[{"serl": 1, "unit_no": "MFW-1-02", "item_no": "SP-1", "item_name": "예비품", "qty": "3", "deliv_plan_date": "2027-04-01"}])
        assert out["changes"][0]["change_kind"] == "DELIV_DATE"
    j = q(login_as("mfpm"), P2, key={"unit_seq": mfw["u2"]}).json()
    assert j["head"]["shift_days"] == 10 and j["sheets"]["hist"]["rows"][0]["change_name"] == "납품예정일"
    assert j["sheets"]["hist"]["rows"][0]["after_val"] == "2027-04-10"
    it = j["sheets"]["deliv"]["rows"][0]
    assert it["item_no"] == "SP-1" and float(it["remain_qty"]) == 3.0


def test_5_3_module_detail_and_save(mfw, login_as, db):
    """# 05 5.3·8.3: 모듈정보 입력 칸 다섯만 저장. 번호·모듈명·호기는 읽기 전용(요청 값을 무시). 저장은 PM·PL만(팀원 403), 낡은 화면은 409."""
    w = mfw
    pm = login_as("mfpm")
    r = q(pm, P3, key={"module_seq": w["module_seq"]})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert (h["module_no"], h["module_name"], h["erp_unit_no"], h["module_text"]) == ("MOD-01", "고압 모듈", "MFW-1-02", "0/4")
    assert [x["task_label"] for x in j["sheets"]["subtasks"]["rows"]][2] == "453 [2호기] 고압 모듈 용접" and j["sheets"]["ncr"]["rows"] == []
    save = {**h, "module_kind_cd": code("5001", "압력부 모듈(하프)"), "erp_item_no": "HP-MOD-02", "erp_item_name": "고압 모듈 2호기", "route_memo": "DRUM-01", "memo": "시험",
            "module_no": "MOD-99", "module_name": "바꾸려 함"}
    r = pm.post(f"{P3}/save", json={"head": save, "sheets": {}})
    assert r.status_code == 200, r.text
    h2 = q(pm, P3, key={"module_seq": w["module_seq"]}).json()["head"]
    assert (h2["module_kind_cd"], h2["erp_item_no"], h2["route_memo"], h2["memo"], h2["module_no"], h2["module_name"]) == (
        code("5001", "압력부 모듈(하프)"), "HP-MOD-02", "DRUM-01", "시험", "MOD-01", "고압 모듈")
    assert login_as("mfdev").post(f"{P3}/save", json={"head": save, "sheets": {}}).status_code == 403        # 팀원은 MF_EDIT 없음
    assert login_as("mfout").post(f"{P3}/save", json={"head": save, "sheets": {}}).status_code == 403
    stale = {**h2, "updated_at": "2020-01-01T00:00:00"}
    assert pm.post(f"{P3}/save", json={"head": stale, "sheets": {}}).status_code == 409
    bad = {**h2, "module_kind_cd": code("5002", "합격")}
    assert pm.post(f"{P3}/save", json={"head": bad, "sheets": {}}).status_code == 422
    assert pm.post(f"{P3}/save", json={"head": {**h2, "module_seq": 99999}, "sheets": {}}).status_code == 404


def test_5_3_duplicate_item_no_warns_only(mfw, db, login_as):
    """# 05 5.3 규칙 ②: 같은 프로젝트의 다른 모듈에 같은 ERP 품번을 적으면 저장은 되고 경고만 한다."""
    from ..pj.pjkit import mk
    from pms.modules.mf.models import MfModule as M

    w = mfw
    with db() as s:
        st = s.get(WbTask, s.scalars(select(WbTask).where(WbTask.task_key == w["mod_key"])).one().parent_seq)
        m2 = mk(s, w["pjt"], "[2호기] 중압 모듈", st, typ="모듈", unit_seq=w["u2"])
        m2.is_leaf = False
        res = mf.register_module(s, pjt_seq=w["pjt"], task_seq=m2.task_seq, task_key=m2.task_key, unit_seq=w["u2"])
        other = res["module_seq"]
    pm = login_as("mfpm")
    h = q(pm, P3, key={"module_seq": w["module_seq"]}).json()["head"]
    assert pm.post(f"{P3}/save", json={"head": {**h, "erp_item_no": "DUP-1"}, "sheets": {}}).json()["message"] == "저장했습니다."
    h2 = q(pm, P3, key={"module_seq": other}).json()["head"]
    r = pm.post(f"{P3}/save", json={"head": {**h2, "erp_item_no": "DUP-1"}, "sheets": {}})
    assert r.status_code == 200 and "같은 ERP 품번" in r.json()["message"]


def test_5_3_module_ncr_tab(mfw, login_as, client, key):
    """# 05 5.3 탭 `NCR`: 그 모듈 아래 작업에 연결된 NCR(종결 포함)."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3]), ncr_row("NCR-OLD", task_key=w["keys"][1], status="종결")])
    j = q(login_as("mfdev"), P3, key={"module_seq": w["module_seq"]}).json()
    assert sorted(r["ncr_no"] for r in j["sheets"]["ncr"]["rows"]) == ["NCR-2027-9931", "NCR-OLD"]
    assert login_as("mfdev").post(f"{P3}/jump/open_ncr", json={"rows": [j["sheets"]["ncr"]["rows"][0]]}).json()["program_id"] == "05-05"


def test_9_1_search_provider_registered(db, mfw, login_as):
    """# 05 2절·9.1: 01 통합 검색에 `모듈` 종류가 붙는다(화면 05-01을 불러온 앱에서)."""
    from pms.modules.sy.search import PROVIDERS

    assert "모듈" in PROVIDERS
